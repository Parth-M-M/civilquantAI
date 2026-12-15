package com.civilquant.offline.data.repository

import com.civilquant.offline.data.local.GcsSyncConfigEntity
import com.civilquant.offline.data.local.MemberEntity
import com.civilquant.offline.data.local.ProjectDao
import com.civilquant.offline.data.local.ProjectEntity
import com.civilquant.offline.data.local.SignOffStatusEntity
import com.civilquant.offline.data.local.SyncHistoryEntity
import com.civilquant.offline.data.remote.CivilQuantApiClient
import com.civilquant.offline.data.remote.GcsSyncConfig
import com.civilquant.offline.data.remote.GcsSyncManager
import com.civilquant.offline.data.remote.GcsSyncResult
import com.civilquant.offline.domain.BaselineBoundsChecker
import com.civilquant.offline.domain.BoqEngine
import com.civilquant.offline.domain.MemberInput
import com.civilquant.offline.domain.MixConfig
import com.civilquant.offline.domain.RawStage3Row
import com.civilquant.offline.domain.SignOffState
import com.civilquant.offline.domain.UnitConversions
import com.civilquant.offline.domain.VerifiedCalculationResult
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.map
import java.math.BigDecimal

/** Persistence abstraction allowing Room-backed production storage and pure-JVM unit tests. */
interface ProjectStore {
    fun observeProjects(): Flow<List<ProjectEntity>>
    suspend fun listProjects(): List<ProjectEntity>
    suspend fun getProject(projectId: String): ProjectEntity?
    suspend fun upsertProject(project: ProjectEntity)
    suspend fun deleteProject(projectId: String)
    suspend fun updateRequiresWebResignoff(
        projectId: String,
        requiresResignoff: Boolean,
        updatedAtEpochMs: Long,
    )

    fun observeMembersForProject(projectId: String): Flow<List<MemberEntity>>
    suspend fun getMembersForProject(projectId: String): List<MemberEntity>
    suspend fun upsertMember(member: MemberEntity)
    suspend fun deleteMember(memberId: String)

    suspend fun getSignOffStatus(projectId: String): SignOffStatusEntity?
    suspend fun upsertSignOffStatus(status: SignOffStatusEntity)

    suspend fun getGcsSyncConfig(): GcsSyncConfigEntity?
    suspend fun upsertGcsSyncConfig(config: GcsSyncConfigEntity)

    suspend fun getSyncHistoryForProject(projectId: String): List<SyncHistoryEntity>
    suspend fun insertSyncHistory(entry: SyncHistoryEntity): Long

    suspend fun replaceProjectWithMembers(
        project: ProjectEntity,
        members: List<MemberEntity>,
        signOffStatus: SignOffStatusEntity? = null,
    )
}

class RoomProjectStore(private val dao: ProjectDao) : ProjectStore {
    override fun observeProjects(): Flow<List<ProjectEntity>> = dao.observeProjects()
    override suspend fun listProjects(): List<ProjectEntity> = dao.listProjects()
    override suspend fun getProject(projectId: String): ProjectEntity? = dao.getProject(projectId)
    override suspend fun upsertProject(project: ProjectEntity) = dao.upsertProject(project)
    override suspend fun deleteProject(projectId: String) = dao.deleteProject(projectId)
    override suspend fun updateRequiresWebResignoff(
        projectId: String,
        requiresResignoff: Boolean,
        updatedAtEpochMs: Long,
    ) = dao.updateRequiresWebResignoff(projectId, requiresResignoff, updatedAtEpochMs)

    override fun observeMembersForProject(projectId: String): Flow<List<MemberEntity>> =
        dao.observeMembersForProject(projectId)

    override suspend fun getMembersForProject(projectId: String): List<MemberEntity> =
        dao.getMembersForProject(projectId)

    override suspend fun upsertMember(member: MemberEntity) = dao.upsertMember(member)
    override suspend fun deleteMember(memberId: String) = dao.deleteMember(memberId)
    override suspend fun getSignOffStatus(projectId: String): SignOffStatusEntity? =
        dao.getSignOffStatus(projectId)

    override suspend fun upsertSignOffStatus(status: SignOffStatusEntity) =
        dao.upsertSignOffStatus(status)

    override suspend fun getGcsSyncConfig(): GcsSyncConfigEntity? = dao.getGcsSyncConfig()
    override suspend fun upsertGcsSyncConfig(config: GcsSyncConfigEntity) =
        dao.upsertGcsSyncConfig(config)

    override suspend fun getSyncHistoryForProject(projectId: String): List<SyncHistoryEntity> =
        dao.getSyncHistoryForProject(projectId)

    override suspend fun insertSyncHistory(entry: SyncHistoryEntity): Long =
        dao.insertSyncHistory(entry)

    override suspend fun replaceProjectWithMembers(
        project: ProjectEntity,
        members: List<MemberEntity>,
        signOffStatus: SignOffStatusEntity?,
    ) = dao.replaceProjectWithMembers(project, members, signOffStatus)
}

/** Pure-JVM in-memory implementation of [ProjectStore] mirroring Room cascade and sort semantics. */
class InMemoryProjectStore : ProjectStore {
    private val lock = Any()
    private val projectsMap = linkedMapOf<String, ProjectEntity>()
    private val membersMap = linkedMapOf<String, MemberEntity>()
    private val signoffsMap = linkedMapOf<String, SignOffStatusEntity>()
    private var gcsConfig: GcsSyncConfigEntity? = null
    private val syncHistoryList = mutableListOf<SyncHistoryEntity>()
    private var nextHistoryId = 1L

    private val projectsFlow = MutableStateFlow<List<ProjectEntity>>(emptyList())
    private val membersFlow = MutableStateFlow<List<MemberEntity>>(emptyList())

    private fun emitProjects() {
        projectsFlow.value = projectsMap.values.sortedByDescending { it.updatedAtEpochMs }
    }

    private fun emitMembers() {
        membersFlow.value = membersMap.values.sortedWith(compareBy<MemberEntity> { it.sortOrder }.thenBy { it.id })
    }

    override fun observeProjects(): Flow<List<ProjectEntity>> = projectsFlow

    override suspend fun listProjects(): List<ProjectEntity> = synchronized(lock) {
        projectsFlow.value
    }

    override suspend fun getProject(projectId: String): ProjectEntity? = synchronized(lock) {
        projectsMap[projectId]
    }

    override suspend fun upsertProject(project: ProjectEntity) {
        synchronized(lock) {
            projectsMap[project.projectId] = project
            emitProjects()
        }
    }

    override suspend fun deleteProject(projectId: String) {
        synchronized(lock) {
            projectsMap.remove(projectId)
            membersMap.entries.removeIf { it.value.projectId == projectId }
            signoffsMap.remove(projectId)
            emitProjects()
            emitMembers()
        }
    }

    override suspend fun updateRequiresWebResignoff(
        projectId: String,
        requiresResignoff: Boolean,
        updatedAtEpochMs: Long,
    ) {
        synchronized(lock) {
            val existing = projectsMap[projectId] ?: return
            projectsMap[projectId] = existing.copy(
                requiresWebResignoff = requiresResignoff,
                updatedAtEpochMs = updatedAtEpochMs,
            )
            emitProjects()
        }
    }

    override fun observeMembersForProject(projectId: String): Flow<List<MemberEntity>> =
        membersFlow.map { list -> list.filter { it.projectId == projectId } }

    override suspend fun getMembersForProject(projectId: String): List<MemberEntity> = synchronized(lock) {
        membersFlow.value.filter { it.projectId == projectId }
    }

    override suspend fun upsertMember(member: MemberEntity) {
        synchronized(lock) {
            membersMap[member.id] = member
            emitMembers()
        }
    }

    override suspend fun deleteMember(memberId: String) {
        synchronized(lock) {
            membersMap.remove(memberId)
            emitMembers()
        }
    }

    override suspend fun getSignOffStatus(projectId: String): SignOffStatusEntity? = synchronized(lock) {
        signoffsMap[projectId]
    }

    override suspend fun upsertSignOffStatus(status: SignOffStatusEntity) {
        synchronized(lock) {
            signoffsMap[status.projectId] = status
        }
    }

    override suspend fun getGcsSyncConfig(): GcsSyncConfigEntity? = synchronized(lock) {
        gcsConfig
    }

    override suspend fun upsertGcsSyncConfig(config: GcsSyncConfigEntity) {
        synchronized(lock) {
            gcsConfig = config
        }
    }

    override suspend fun getSyncHistoryForProject(projectId: String): List<SyncHistoryEntity> = synchronized(lock) {
        syncHistoryList
            .filter { it.projectId == projectId }
            .sortedWith(compareByDescending<SyncHistoryEntity> { it.syncedAtEpochMs }.thenByDescending { it.id })
    }

    override suspend fun insertSyncHistory(entry: SyncHistoryEntity): Long = synchronized(lock) {
        val id = nextHistoryId++
        syncHistoryList += entry.copy(id = id)
        id
    }

    override suspend fun replaceProjectWithMembers(
        project: ProjectEntity,
        members: List<MemberEntity>,
        signOffStatus: SignOffStatusEntity?,
    ) {
        synchronized(lock) {
            projectsMap[project.projectId] = project
            membersMap.entries.removeIf { it.value.projectId == project.projectId }
            for (member in members) {
                membersMap[member.id] = member
            }
            if (signOffStatus != null) {
                signoffsMap[project.projectId] = signOffStatus
            }
            emitProjects()
            emitMembers()
        }
    }
}

/**
 * Offline-first project repository coordinating Room/in-memory storage, deterministic Stage 4 BOQ
 * verification, `.cqoffline.json` import/export, and GCS bucket sync while enforcing the
 * `requiresWebResignoff` latch on any local edit.
 */
class ProjectRepository(
    private val store: ProjectStore,
    private val gcsSyncManager: GcsSyncManager = GcsSyncManager(),
    private val apiClient: CivilQuantApiClient? = null,
    private val clockMs: () -> Long = { System.currentTimeMillis() },
) {

    fun observeProjects(): Flow<List<ProjectEntity>> = store.observeProjects()

    suspend fun listProjects(): List<ProjectEntity> = store.listProjects()

    suspend fun getProject(projectId: String): ProjectEntity? = store.getProject(projectId)

    suspend fun createBlankProject(
        projectId: String,
        name: String,
        mixConfig: MixConfig = MixConfig(),
    ): ProjectEntity {
        val now = clockMs()
        val project = ProjectEntity(
            projectId = projectId,
            jobId = null,
            name = name.trim().ifEmpty { "Untitled Project" },
            sourceSnapshotSha256 = null,
            requiresWebResignoff = false,
            mixConfigJson = CqOfflineCodec.encodeMixConfig(mixConfig),
            projectMetaJson = CqOfflineCodec.encodeProjectMeta(mapOf("project_name" to name)),
            updatedAtEpochMs = now,
        )
        store.replaceProjectWithMembers(
            project = project,
            members = emptyList(),
            signOffStatus = SignOffStatusEntity(
                projectId = projectId,
                requiresWebResignoff = false,
                baselinePassed = false,
                updatedAtEpochMs = now,
            ),
        )
        return project
    }

    suspend fun deleteProject(projectId: String) = store.deleteProject(projectId)

    fun observeMembers(projectId: String): Flow<List<MemberInput>> =
        store.observeMembersForProject(projectId).map { rows -> rows.map(::entityToMember) }

    suspend fun getMembers(projectId: String): List<MemberInput> =
        store.getMembersForProject(projectId).map(::entityToMember)

    suspend fun getMixConfig(projectId: String): MixConfig {
        val project = store.getProject(projectId) ?: return MixConfig()
        return CqOfflineCodec.decodeMixConfig(project.mixConfigJson)
    }

    suspend fun getSignOffStatus(projectId: String): SignOffStatusEntity? =
        store.getSignOffStatus(projectId)

    suspend fun saveMember(
        projectId: String,
        member: MemberInput,
        sortOrder: Int? = null,
    ) {
        val existingMembers = store.getMembersForProject(projectId)
        val resolvedSort = sortOrder
            ?: existingMembers.firstOrNull { it.id == member.id }?.sortOrder
            ?: ((existingMembers.maxOfOrNull { it.sortOrder } ?: -1) + 1)

        val entity = memberToEntity(projectId, member, resolvedSort)
        store.upsertMember(entity)
        latchRequiresWebResignoff(projectId)
    }

    suspend fun deleteMember(projectId: String, memberId: String) {
        store.deleteMember(memberId)
        latchRequiresWebResignoff(projectId)
    }

    suspend fun updateMixConfig(projectId: String, mixConfig: MixConfig) {
        val project = store.getProject(projectId)
            ?: throw IllegalArgumentException("Project '$projectId' not found.")
        val now = clockMs()
        store.upsertProject(
            project.copy(
                mixConfigJson = CqOfflineCodec.encodeMixConfig(mixConfig),
                requiresWebResignoff = true,
                updatedAtEpochMs = now,
            ),
        )
        latchSignOffEntity(projectId, now)
    }

    suspend fun importCqOfflineBundle(bundleJson: String): ProjectEntity {
        val bundle = CqOfflineCodec.decode(bundleJson)
        return importCqOfflineBundle(bundle)
    }

    suspend fun importCqOfflineBundle(bundle: CqOfflineBundle): ProjectEntity {
        val now = clockMs()
        val projectId = bundle.jobId.trim()
        require(projectId.isNotEmpty()) { "Bundle job_id must not be blank." }
        val metaName = (bundle.projectMeta["project_name"] as? String)?.trim().orEmpty()
        val projectName = metaName.ifEmpty { "Job $projectId" }

        val project = ProjectEntity(
            projectId = projectId,
            jobId = projectId,
            name = projectName,
            sourceSnapshotSha256 = bundle.sourceSnapshotSha256.ifBlank { null },
            requiresWebResignoff = bundle.requiresWebResignoff,
            mixConfigJson = CqOfflineCodec.gson.toJson(bundle.mixConfig),
            projectMetaJson = CqOfflineCodec.encodeProjectMeta(bundle.projectMeta),
            updatedAtEpochMs = now,
        )

        val memberEntities = bundle.members.mapIndexed { index, m ->
            val domain = m.toDomain()
            MemberEntity(
                id = m.id,
                projectId = projectId,
                memberType = domain.memberType,
                subtype = m.subtype,
                qty = m.qty,
                concreteGrade = m.concreteGrade,
                steelGrade = m.steelGrade,
                sortOrder = index,
                payloadJson = CqOfflineCodec.gson.toJson(m),
            )
        }

        val signOff = SignOffStatusEntity(
            projectId = projectId,
            signedBy = bundle.signedBy.ifBlank { null },
            snapshotSha256 = bundle.sourceSnapshotSha256.ifBlank { null },
            requiresWebResignoff = bundle.requiresWebResignoff,
            baselinePassed = !bundle.requiresWebResignoff,
            invalidatedReason = if (bundle.requiresWebResignoff) ANDROID_OFFLINE_EDIT_REASON else null,
            updatedAtEpochMs = now,
        )

        store.replaceProjectWithMembers(project, memberEntities, signOff)
        return project
    }

    suspend fun exportCqOfflineBundleJson(projectId: String): String {
        val project = store.getProject(projectId)
            ?: throw IllegalArgumentException("Project '$projectId' not found.")
        val members = getMembers(projectId)
        val mixConfig = CqOfflineCodec.decodeMixConfig(project.mixConfigJson)
        val signOff = store.getSignOffStatus(projectId)
        val meta = CqOfflineCodec.decodeProjectMeta(project.projectMetaJson)
        val boq = BoqEngine.calculateProjectBoq(members, mixConfig)
        val requiresResignoff = project.requiresWebResignoff || (signOff?.requiresWebResignoff == true)

        val bundle = CqOfflineBundle(
            schemaVersion = CQOFFLINE_SCHEMA_VERSION,
            jobId = project.jobId ?: project.projectId,
            sourceSnapshotSha256 = project.sourceSnapshotSha256 ?: signOff?.snapshotSha256.orEmpty(),
            requiresWebResignoff = requiresResignoff,
            signedBy = signOff?.signedBy.orEmpty(),
            signedAt = "",
            projectMeta = meta,
            mixConfig = CqOfflineMixConfig.fromDomain(mixConfig),
            members = members.map { CqOfflineMember.fromDomain(it) },
            boqSummary = CqOfflineBoqSummary.fromDomain(boq),
        )
        return CqOfflineCodec.encode(bundle)
    }

    suspend fun calculateAndVerifyProject(projectId: String): VerifiedCalculationResult {
        val project = store.getProject(projectId)
            ?: throw IllegalArgumentException("Project '$projectId' not found.")
        val members = getMembers(projectId)
        val mixConfig = CqOfflineCodec.decodeMixConfig(project.mixConfigJson)
        val signOffEntity = store.getSignOffStatus(projectId)
        val rawRows = members.map { buildRawStage3Row(it, mixConfig) }

        val resignoffLatched = project.requiresWebResignoff || (signOffEntity?.requiresWebResignoff == true)
        val signOffState = SignOffState(
            isValid = !resignoffLatched,
            invalidatedReason = if (resignoffLatched) {
                signOffEntity?.invalidatedReason ?: ANDROID_OFFLINE_EDIT_REASON
            } else {
                signOffEntity?.invalidatedReason
            },
            signedBy = signOffEntity?.signedBy,
            snapshotSha256 = project.sourceSnapshotSha256 ?: signOffEntity?.snapshotSha256,
        )

        val result = BaselineBoundsChecker.runVerifiedCalculationLoop(
            rawRows = rawRows,
            members = members,
            mixConfig = mixConfig,
            signoff = signOffState,
        )

        val now = clockMs()
        val updatedSignOff = (signOffEntity ?: SignOffStatusEntity(projectId = projectId)).copy(
            requiresWebResignoff = resignoffLatched,
            baselinePassed = result.report.passed,
            invalidatedReason = if (resignoffLatched) {
                signOffEntity?.invalidatedReason ?: ANDROID_OFFLINE_EDIT_REASON
            } else {
                result.signoff.invalidatedReason
            },
            updatedAtEpochMs = now,
        )
        store.upsertSignOffStatus(updatedSignOff)
        return result
    }

    suspend fun getGcsConfig(): GcsSyncConfigEntity? = store.getGcsSyncConfig()

    suspend fun saveGcsConfig(
        bucketName: String,
        prefix: String = "",
        accessTokenPlaceholder: String = "",
    ): GcsSyncConfigEntity {
        val cleanBucket = gcsSyncManager.validateBucketName(bucketName)
        val cleanPrefix = gcsSyncManager.sanitizePrefix(prefix)
        val entity = GcsSyncConfigEntity(
            id = 1,
            bucketName = cleanBucket,
            prefix = cleanPrefix,
            accessTokenPlaceholder = accessTokenPlaceholder,
            updatedAtEpochMs = clockMs(),
        )
        store.upsertGcsSyncConfig(entity)
        return entity
    }

    suspend fun pullProjectFromGcs(jobId: String, accessToken: String): GcsSyncResult {
        val cfgEntity = store.getGcsSyncConfig()
            ?: return GcsSyncResult(success = false, message = "GCS sync is not configured.")
        val rawResult = gcsSyncManager.pullBundle(
            config = GcsSyncConfig(cfgEntity.bucketName, cfgEntity.prefix, accessToken),
            jobId = jobId,
        )
        var finalResult = rawResult
        if (rawResult.success) {
            val rawJson = rawResult.bundleJson
            if (rawJson.isNullOrBlank()) {
                finalResult = rawResult.copy(
                    success = false,
                    bundleJson = null,
                    message = "Downloaded .cqoffline.json is empty.",
                )
            } else {
                try {
                    val bundle = CqOfflineCodec.decode(rawJson)
                    require(bundle.jobId.trim() == jobId.trim()) {
                        "Bundle job_id '${bundle.jobId}' does not match target job '$jobId'."
                    }
                    importCqOfflineBundle(bundle)
                } catch (exc: Exception) {
                    finalResult = rawResult.copy(
                        success = false,
                        bundleJson = null,
                        message = exc.message ?: "Failed to import pulled .cqoffline.json bundle.",
                    )
                }
            }
        }
        store.insertSyncHistory(
            SyncHistoryEntity(
                projectId = jobId,
                direction = "pull",
                objectUri = finalResult.objectUri,
                status = if (finalResult.success) "ok" else "error",
                message = finalResult.message,
                syncedAtEpochMs = clockMs(),
            ),
        )
        return finalResult
    }

    suspend fun pushProjectToGcs(projectId: String, accessToken: String): GcsSyncResult {
        val cfgEntity = store.getGcsSyncConfig()
            ?: return GcsSyncResult(success = false, message = "GCS sync is not configured.")
        val project = store.getProject(projectId)
            ?: return GcsSyncResult(success = false, message = "Project '$projectId' not found.")
        val remoteJobId = project.jobId ?: project.projectId
        val bundleJson = exportCqOfflineBundleJson(projectId)
        val result = gcsSyncManager.pushBundle(
            config = GcsSyncConfig(cfgEntity.bucketName, cfgEntity.prefix, accessToken),
            jobId = remoteJobId,
            bundleJson = bundleJson,
        )
        store.insertSyncHistory(
            SyncHistoryEntity(
                projectId = projectId,
                direction = "push",
                objectUri = result.objectUri,
                status = if (result.success) "ok" else "error",
                message = result.message,
                syncedAtEpochMs = clockMs(),
            ),
        )
        return result
    }

    suspend fun getSyncHistory(projectId: String): List<SyncHistoryEntity> =
        store.getSyncHistoryForProject(projectId)

    suspend fun importFromBackendExport(jobId: String): ProjectEntity {
        val client = apiClient
            ?: throw IllegalStateException("CivilQuantApiClient is not configured on ProjectRepository.")
        val bytes = client.exportArtifact(jobId, "cqoffline_json")
        return importCqOfflineBundle(bytes.toString(Charsets.UTF_8))
    }

    private suspend fun latchRequiresWebResignoff(projectId: String) {
        val now = clockMs()
        store.updateRequiresWebResignoff(projectId, requiresResignoff = true, updatedAtEpochMs = now)
        latchSignOffEntity(projectId, now)
    }

    private suspend fun latchSignOffEntity(projectId: String, now: Long) {
        val existing = store.getSignOffStatus(projectId)
        val updated = (existing ?: SignOffStatusEntity(projectId = projectId)).copy(
            requiresWebResignoff = true,
            invalidatedReason = ANDROID_OFFLINE_EDIT_REASON,
            updatedAtEpochMs = now,
        )
        store.upsertSignOffStatus(updated)
    }

    private fun entityToMember(entity: MemberEntity): MemberInput =
        if (entity.payloadJson.isNotBlank() && entity.payloadJson.trim() != "{}") {
            CqOfflineCodec.decodeMember(entity.payloadJson)
        } else {
            MemberInput(
                id = entity.id,
                memberType = entity.memberType,
                subtype = entity.subtype,
                qty = entity.qty,
                concreteGrade = entity.concreteGrade,
                steelGrade = entity.steelGrade,
            )
        }

    private fun memberToEntity(
        projectId: String,
        member: MemberInput,
        sortOrder: Int,
    ): MemberEntity {
        val qtyVal = UnitConversions.toFiniteDouble(member.qty) ?: 1.0
        return MemberEntity(
            id = member.id,
            projectId = projectId,
            memberType = member.memberType.trim().lowercase(),
            subtype = member.subtype,
            qty = qtyVal,
            concreteGrade = member.concreteGrade,
            steelGrade = member.steelGrade,
            sortOrder = sortOrder,
            payloadJson = CqOfflineCodec.encodeMember(member),
        )
    }

    private fun buildRawStage3Row(member: MemberInput, mixConfig: MixConfig): RawStage3Row {
        val mType = member.memberType.trim().lowercase()
        val qtyVal = UnitConversions.toFiniteDouble(member.qty) ?: 1.0
        val qtyStr = if (qtyVal == qtyVal.toLong().toDouble()) {
            qtyVal.toLong().toString()
        } else {
            qtyVal.toString()
        }

        var width = ""
        var depthOrThick = ""
        var spanOrLength = ""
        var breadth = ""

        when (mType) {
            "column" -> {
                width = meterStr(member.widthM)
                depthOrThick = meterStr(member.depthM)
                spanOrLength = meterStr(member.heightM)
            }
            "beam" -> {
                width = meterStr(member.widthM)
                depthOrThick = meterStr(member.depthM)
                spanOrLength = meterStr(member.lengthM)
                breadth = meterStr(member.slabThicknessM)
            }
            "slab" -> {
                depthOrThick = meterStr(member.thicknessM)
                spanOrLength = meterStr(member.lxM)
                breadth = meterStr(member.lyM)
            }
            "footing" -> {
                spanOrLength = meterStr(member.lengthM)
                breadth = meterStr(member.breadthM)
                val dEdge = UnitConversions.parseLengthToMeters(member.edgeDepthM)
                val dTotal = UnitConversions.parseLengthToMeters(member.totalDepthM)
                depthOrThick = if (dTotal > dEdge && dEdge > 0.0) {
                    "${meterStr(dEdge)}/${meterStr(dTotal)}"
                } else {
                    meterStr(dEdge)
                }
            }
            "staircase" -> {
                width = meterStr(member.widthM)
                depthOrThick = meterStr(member.waistThicknessM)
                spanOrLength = meterStr(member.runM)
                breadth = meterStr(member.riseM)
            }
            "shear_wall" -> {
                width = meterStr(member.thicknessM)
                depthOrThick = meterStr(member.heightM)
                spanOrLength = meterStr(member.lengthM)
            }
        }

        return RawStage3Row(
            rowId = member.id,
            elementType = mType.uppercase(),
            mark = member.id,
            width = width,
            depthOrThick = depthOrThick,
            spanOrLength = spanOrLength,
            breadth = breadth,
            planCount = qtyStr,
            concreteGrade = member.concreteGrade ?: mixConfig.concreteGrade,
            steelGrade = member.steelGrade ?: mixConfig.steelGrade,
            sourceUnit = "m",
            statusFlag = "OK",
            manualReviewStatus = "VERIFIED",
        )
    }

    private fun meterStr(raw: Any?): String {
        val v = UnitConversions.parseLengthToMeters(raw)
        if (v <= 0.0) return ""
        val clean = BigDecimal.valueOf(v).stripTrailingZeros().toPlainString()
        return "${clean}m"
    }

    companion object {
        const val ANDROID_OFFLINE_EDIT_REASON = "ANDROID_OFFLINE_EDIT"
    }
}
