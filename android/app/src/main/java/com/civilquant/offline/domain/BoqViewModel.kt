package com.civilquant.offline.domain

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.civilquant.offline.data.local.GcsSyncConfigEntity
import com.civilquant.offline.data.local.ProjectEntity
import com.civilquant.offline.data.local.SyncHistoryEntity
import com.civilquant.offline.data.remote.ApiException
import com.civilquant.offline.data.remote.ApiUser
import com.civilquant.offline.data.remote.CalculateResponse
import com.civilquant.offline.data.remote.CivilQuantApiClient
import com.civilquant.offline.data.remote.GcsConfigDto
import com.civilquant.offline.data.remote.GcsSyncConfig
import com.civilquant.offline.data.remote.GcsSyncManager
import com.civilquant.offline.data.remote.JobDetailResponse
import com.civilquant.offline.data.remote.JobSummaryDto
import com.civilquant.offline.data.remote.Stage3RowDto
import com.civilquant.offline.data.remote.UploadFilePart
import com.civilquant.offline.data.remote.VaultSlotDto
import com.civilquant.offline.data.repository.ProjectRepository
import com.civilquant.offline.export.BoqPdfExporter
import com.civilquant.offline.export.BoqPdfReportModel
import com.civilquant.offline.export.OfflineProjectRecord
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicInteger

enum class AppMode {
    OFFLINE,
    ONLINE,
}

data class BoqUiState(
    val appMode: AppMode = AppMode.OFFLINE,
    // Offline State
    val projects: List<ProjectEntity> = emptyList(),
    val activeProject: OfflineProjectRecord? = null,
    val calculationResult: VerifiedCalculationResult? = null,
    val lastReportModel: BoqPdfReportModel? = null,
    val gcsConfig: GcsSyncConfigEntity? = null,
    val syncHistory: List<SyncHistoryEntity> = emptyList(),
    // Online Server Parity State
    val serverUrl: String = "http://10.0.2.2:8000",
    val authUserEmail: String? = null,
    val authUser: ApiUser? = null,
    val apiKeys: List<VaultSlotDto> = emptyList(),
    val remoteGcsConfig: GcsConfigDto? = null,
    val remoteGcsLeastPrivilegeNote: String? = null,
    val tokenUsage: Map<String, Any?>? = null,
    val remoteJobs: List<JobSummaryDto> = emptyList(),
    val activeRemoteJob: JobDetailResponse? = null,
    val remoteRows: List<Stage3RowDto> = emptyList(),
    val selectedRowId: String? = null,
    val selectedCropPngBytes: ByteArray? = null,
    val selectedPagePngBytes: ByteArray? = null,
    val remoteCalcResult: CalculateResponse? = null,
    val remoteAdvisoryMd: String? = null,
    val stage4CBlockedReason: String? = null,
    val lastVerifyEmailToken: String? = null,
    val lastResetToken: String? = null,
    // Shared Preferences & Feedback
    val privacyAccepted: Boolean = false,
    val isDarkTheme: Boolean = false,
    val isBusy: Boolean = false,
    val statusMessage: String? = null,
    val errorMessage: String? = null,
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is BoqUiState) return false
        return appMode == other.appMode &&
            projects == other.projects &&
            activeProject == other.activeProject &&
            calculationResult == other.calculationResult &&
            lastReportModel == other.lastReportModel &&
            gcsConfig == other.gcsConfig &&
            syncHistory == other.syncHistory &&
            serverUrl == other.serverUrl &&
            authUserEmail == other.authUserEmail &&
            authUser == other.authUser &&
            apiKeys == other.apiKeys &&
            remoteGcsConfig == other.remoteGcsConfig &&
            remoteGcsLeastPrivilegeNote == other.remoteGcsLeastPrivilegeNote &&
            tokenUsage == other.tokenUsage &&
            remoteJobs == other.remoteJobs &&
            activeRemoteJob == other.activeRemoteJob &&
            remoteRows == other.remoteRows &&
            selectedRowId == other.selectedRowId &&
            nullableByteArrayEquals(selectedCropPngBytes, other.selectedCropPngBytes) &&
            nullableByteArrayEquals(selectedPagePngBytes, other.selectedPagePngBytes) &&
            remoteCalcResult == other.remoteCalcResult &&
            remoteAdvisoryMd == other.remoteAdvisoryMd &&
            stage4CBlockedReason == other.stage4CBlockedReason &&
            lastVerifyEmailToken == other.lastVerifyEmailToken &&
            lastResetToken == other.lastResetToken &&
            privacyAccepted == other.privacyAccepted &&
            isDarkTheme == other.isDarkTheme &&
            isBusy == other.isBusy &&
            statusMessage == other.statusMessage &&
            errorMessage == other.errorMessage
    }

    override fun hashCode(): Int {
        var result = appMode.hashCode()
        result = 31 * result + projects.hashCode()
        result = 31 * result + (activeProject?.hashCode() ?: 0)
        result = 31 * result + (calculationResult?.hashCode() ?: 0)
        result = 31 * result + (lastReportModel?.hashCode() ?: 0)
        result = 31 * result + (gcsConfig?.hashCode() ?: 0)
        result = 31 * result + syncHistory.hashCode()
        result = 31 * result + serverUrl.hashCode()
        result = 31 * result + (authUserEmail?.hashCode() ?: 0)
        result = 31 * result + (authUser?.hashCode() ?: 0)
        result = 31 * result + apiKeys.hashCode()
        result = 31 * result + (remoteGcsConfig?.hashCode() ?: 0)
        result = 31 * result + (remoteGcsLeastPrivilegeNote?.hashCode() ?: 0)
        result = 31 * result + (tokenUsage?.hashCode() ?: 0)
        result = 31 * result + remoteJobs.hashCode()
        result = 31 * result + (activeRemoteJob?.hashCode() ?: 0)
        result = 31 * result + remoteRows.hashCode()
        result = 31 * result + (selectedRowId?.hashCode() ?: 0)
        result = 31 * result + (selectedCropPngBytes?.contentHashCode() ?: 0)
        result = 31 * result + (selectedPagePngBytes?.contentHashCode() ?: 0)
        result = 31 * result + (remoteCalcResult?.hashCode() ?: 0)
        result = 31 * result + (remoteAdvisoryMd?.hashCode() ?: 0)
        result = 31 * result + (stage4CBlockedReason?.hashCode() ?: 0)
        result = 31 * result + (lastVerifyEmailToken?.hashCode() ?: 0)
        result = 31 * result + (lastResetToken?.hashCode() ?: 0)
        result = 31 * result + privacyAccepted.hashCode()
        result = 31 * result + isDarkTheme.hashCode()
        result = 31 * result + isBusy.hashCode()
        result = 31 * result + (statusMessage?.hashCode() ?: 0)
        result = 31 * result + (errorMessage?.hashCode() ?: 0)
        return result
    }

    companion object {
        private fun nullableByteArrayEquals(a: ByteArray?, b: ByteArray?): Boolean =
            when {
                a === b -> true
                a == null || b == null -> false
                else -> a.contentEquals(b)
            }
    }
}

class BoqViewModel(
    private val repository: ProjectRepository,
    private val gcsSyncManager: GcsSyncManager,
    private val apiClient: CivilQuantApiClient,
    private val pdfExporter: BoqPdfExporter = BoqPdfExporter(),
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
) : ViewModel() {

    private val activeBusyCount = AtomicInteger(0)

    private val _uiState = MutableStateFlow(
        BoqUiState(
            serverUrl = apiClient.currentBaseUrl().ifBlank { "http://10.0.2.2:8000" },
            authUserEmail = apiClient.currentSession().user?.email?.takeIf { it.isNotBlank() },
            authUser = apiClient.currentSession().user,
        ),
    )
    val uiState: StateFlow<BoqUiState> = _uiState.asStateFlow()

    // ------------------------------------------------------------------
    // Mode & Shared UI Preferences
    // ------------------------------------------------------------------
    fun setAppMode(mode: AppMode) {
        _uiState.update { it.copy(appMode = mode, errorMessage = null) }
    }

    fun setServerUrl(url: String) {
        try {
            apiClient.setBaseUrl(url)
            _uiState.update {
                it.copy(
                    serverUrl = apiClient.currentBaseUrl(),
                    errorMessage = null,
                    statusMessage = "Server URL set to ${apiClient.currentBaseUrl()}",
                )
            }
        } catch (exc: Exception) {
            _uiState.update { it.copy(errorMessage = exc.message ?: "Invalid server URL.") }
        }
    }

    fun setPrivacyAccepted(accepted: Boolean) {
        _uiState.update { it.copy(privacyAccepted = accepted) }
    }

    fun toggleTheme(dark: Boolean) {
        _uiState.update { it.copy(isDarkTheme = dark) }
    }

    fun clearMessages() {
        _uiState.update { it.copy(statusMessage = null, errorMessage = null) }
    }

    fun clearStatusMessage() {
        _uiState.update { it.copy(statusMessage = null) }
    }

    fun clearErrorMessage() {
        _uiState.update { it.copy(errorMessage = null) }
    }

    // ------------------------------------------------------------------
    // Offline Mode Actions
    // ------------------------------------------------------------------
    fun loadProjects(): Job = launchAction { loadProjectsNow() }

    suspend fun loadProjectsNow() {
        val projects = withContext(ioDispatcher) { repository.listProjects() }
        val gcs = withContext(ioDispatcher) { repository.getGcsConfig() }
        val currentId = _uiState.value.activeProject?.projectId
        val refreshedActive = currentId?.let { id ->
            if (projects.any { it.projectId == id }) loadProjectRecord(id) else null
        }
        val history = refreshedActive?.let {
            withContext(ioDispatcher) { repository.getSyncHistory(it.projectId) }
        } ?: emptyList()

        _uiState.update {
            it.copy(
                projects = projects,
                gcsConfig = gcs,
                activeProject = refreshedActive,
                syncHistory = history,
            )
        }
    }

    fun selectProject(projectId: String): Job = launchAction { selectProjectNow(projectId) }

    suspend fun selectProjectNow(projectId: String) {
        val record = loadProjectRecord(projectId)
            ?: throw IllegalArgumentException("Project '$projectId' not found.")
        val calc = withContext(ioDispatcher) { repository.calculateAndVerifyProject(projectId) }
        val updatedRecord = loadProjectRecord(projectId) ?: record
        val reportModel = pdfExporter.buildReportModel(updatedRecord, calc)
        val projects = withContext(ioDispatcher) { repository.listProjects() }
        val gcs = withContext(ioDispatcher) { repository.getGcsConfig() }
        val history = withContext(ioDispatcher) { repository.getSyncHistory(projectId) }

        _uiState.update {
            it.copy(
                projects = projects,
                activeProject = updatedRecord,
                calculationResult = calc,
                lastReportModel = reportModel,
                gcsConfig = gcs,
                syncHistory = history,
                statusMessage = "Loaded offline project '${updatedRecord.name}'.",
            )
        }
    }

    fun createProject(name: String, mixConfig: MixConfig = MixConfig()): Job =
        launchAction { createProjectNow(name, mixConfig) }

    suspend fun createProjectNow(name: String, mixConfig: MixConfig = MixConfig()) {
        val id = "proj-${UUID.randomUUID().toString().take(8)}"
        withContext(ioDispatcher) { repository.createBlankProject(id, name, mixConfig) }
        selectProjectNow(id)
        _uiState.update { it.copy(statusMessage = "Created offline project '${name.trim().ifEmpty { "Untitled Project" }}'.") }
    }

    fun deleteProject(projectId: String): Job = launchAction { deleteProjectNow(projectId) }

    suspend fun deleteProjectNow(projectId: String) {
        withContext(ioDispatcher) { repository.deleteProject(projectId) }
        val projects = withContext(ioDispatcher) { repository.listProjects() }
        val wasActive = _uiState.value.activeProject?.projectId == projectId
        _uiState.update {
            it.copy(
                projects = projects,
                activeProject = if (wasActive) null else it.activeProject,
                calculationResult = if (wasActive) null else it.calculationResult,
                lastReportModel = if (wasActive) null else it.lastReportModel,
                syncHistory = if (wasActive) emptyList() else it.syncHistory,
                statusMessage = "Deleted offline project.",
            )
        }
    }

    fun importBundleJson(json: String): Job = launchAction { importBundleJsonNow(json) }

    suspend fun importBundleJsonNow(json: String) {
        val entity = withContext(ioDispatcher) { repository.importCqOfflineBundle(json) }
        selectProjectNow(entity.projectId)
        _uiState.update { it.copy(statusMessage = "Imported '${entity.name}' (${entity.projectId}).") }
    }

    fun saveMember(member: MemberInput): Job = launchAction { saveMemberNow(member) }

    suspend fun saveMemberNow(member: MemberInput) {
        val active = requireActiveOfflineProject()
        withContext(ioDispatcher) { repository.saveMember(active.projectId, member) }
        refreshActiveOfflineCalculation(active.projectId, "Saved member '${member.id}'.")
    }

    fun deleteMember(memberId: String): Job = launchAction { deleteMemberNow(memberId) }

    suspend fun deleteMemberNow(memberId: String) {
        val active = requireActiveOfflineProject()
        withContext(ioDispatcher) { repository.deleteMember(active.projectId, memberId) }
        refreshActiveOfflineCalculation(active.projectId, "Deleted member '$memberId'.")
    }

    fun updateMixConfig(mix: MixConfig): Job = launchAction { updateMixConfigNow(mix) }

    suspend fun updateMixConfigNow(mix: MixConfig) {
        val active = requireActiveOfflineProject()
        withContext(ioDispatcher) { repository.updateMixConfig(active.projectId, mix) }
        refreshActiveOfflineCalculation(active.projectId, "Updated mix configuration (${mix.concreteGrade}).")
    }

    fun recalculate(): Job = launchAction { recalculateNow() }

    suspend fun recalculateNow() {
        val active = requireActiveOfflineProject()
        refreshActiveOfflineCalculation(active.projectId, "Recalculated BOQ and Stage 4C bounds.")
    }

    suspend fun exportBundleJson(): String {
        val active = _uiState.value.activeProject
            ?: throw IllegalStateException("No active offline project selected.")
        return withContext(ioDispatcher) {
            repository.exportCqOfflineBundleJson(active.projectId)
        }
    }

    suspend fun exportPdf(outputFile: File): Result<File> {
        val active = _uiState.value.activeProject
            ?: return failPdf("No active offline project selected.")
        val calc = _uiState.value.calculationResult
            ?: return failPdf("Project BOQ has not been calculated yet.")

        if (!calc.report.passed || !calc.report.stage5Unlocked) {
            val reason = when {
                !calc.report.passed -> {
                    val codes = calc.report.violations.joinToString(", ") { it.code }.ifBlank { "BOUNDS_VIOLATION" }
                    "PDF export blocked: Stage 4C bounds verification failed ($codes)."
                }
                active.requiresWebResignoff || !calc.signoff.isValid -> {
                    "PDF export blocked: Stage 5 locked until web re-sign-off (${calc.signoff.invalidatedReason ?: "REQUIRES_WEB_RESIGNOFF"})."
                }
                else -> "PDF export blocked: Stage 5 verification is not unlocked."
            }
            return failPdf(reason)
        }

        beginBusy(clearError = true)
        return try {
            val model = pdfExporter.buildReportModel(active, calc)
            val written = withContext(ioDispatcher) { pdfExporter.exportToFile(model, outputFile) }
            _uiState.update {
                it.copy(
                    lastReportModel = model,
                    errorMessage = null,
                    statusMessage = "Exported A4 BOQ PDF to ${written.name}.",
                )
            }
            Result.success(written)
        } catch (ce: CancellationException) {
            throw ce
        } catch (exc: Exception) {
            val msg = exc.message ?: "Failed to write PDF file."
            _uiState.update { it.copy(errorMessage = msg) }
            Result.failure(exc)
        } finally {
            endBusy()
        }
    }

    fun pullFromGcs(config: GcsSyncConfig, jobId: String): Job =
        launchAction { pullFromGcsNow(config, jobId) }

    suspend fun pullFromGcsNow(config: GcsSyncConfig, jobId: String) {
        val savedCfg = withContext(ioDispatcher) {
            repository.saveGcsConfig(
                bucketName = config.bucketName,
                prefix = config.prefix,
                accessTokenPlaceholder = "",
            )
        }
        val result = withContext(ioDispatcher) {
            repository.pullProjectFromGcs(jobId = jobId, accessToken = config.accessToken)
        }
        if (result.success) {
            selectProjectNow(jobId.trim())
            _uiState.update {
                it.copy(
                    gcsConfig = savedCfg,
                    statusMessage = result.message,
                    errorMessage = null,
                )
            }
        } else {
            val activeId = _uiState.value.activeProject?.projectId
            val history = if (activeId != null) {
                withContext(ioDispatcher) { repository.getSyncHistory(activeId) }
            } else {
                emptyList()
            }
            _uiState.update {
                it.copy(
                    gcsConfig = savedCfg,
                    syncHistory = history,
                    errorMessage = result.message,
                )
            }
        }
    }

    fun pushToGcs(config: GcsSyncConfig): Job =
        launchAction { pushToGcsNow(config) }

    suspend fun pushToGcsNow(config: GcsSyncConfig) {
        val active = requireActiveOfflineProject()
        val savedCfg = withContext(ioDispatcher) {
            repository.saveGcsConfig(
                bucketName = config.bucketName,
                prefix = config.prefix,
                accessTokenPlaceholder = "",
            )
        }
        val result = withContext(ioDispatcher) {
            repository.pushProjectToGcs(projectId = active.projectId, accessToken = config.accessToken)
        }
        val history = withContext(ioDispatcher) { repository.getSyncHistory(active.projectId) }
        _uiState.update {
            if (result.success) {
                it.copy(
                    gcsConfig = savedCfg,
                    syncHistory = history,
                    statusMessage = result.message,
                    errorMessage = null,
                )
            } else {
                it.copy(
                    gcsConfig = savedCfg,
                    syncHistory = history,
                    errorMessage = result.message,
                )
            }
        }
    }

    // ------------------------------------------------------------------
    // Online Web Parity — Auth
    // ------------------------------------------------------------------
    fun signup(email: String, password: String): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.signup(email, password) }
        _uiState.update {
            it.copy(
                lastVerifyEmailToken = resp.verifyEmailToken,
                tokenUsage = resp.tokenUsage ?: it.tokenUsage,
                statusMessage = "Account registered for ${resp.user.email}.",
            )
        }
    }

    fun verifyEmail(token: String): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.verifyEmail(token) }
        _uiState.update {
            it.copy(
                authUser = resp.user,
                authUserEmail = resp.user.email.ifBlank { it.authUserEmail },
                statusMessage = if (resp.verified) "Email verified." else "Email verification status updated.",
            )
        }
    }

    fun login(email: String, password: String): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.login(email, password) }
        _uiState.update {
            it.copy(
                authUser = resp.user,
                authUserEmail = resp.user.email,
                tokenUsage = resp.tokenUsage ?: it.tokenUsage,
                statusMessage = "Signed in as ${resp.user.email}.",
            )
        }
    }

    fun forgotPassword(email: String): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.forgotPassword(email) }
        _uiState.update {
            it.copy(
                lastResetToken = resp.resetToken,
                statusMessage = resp.message.ifBlank { "Password reset requested." },
            )
        }
    }

    fun resetPassword(token: String, newPassword: String): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.resetPassword(token, newPassword) }
        _uiState.update {
            it.copy(
                statusMessage = if (resp.ok) "Password reset successful." else "Password reset completed.",
            )
        }
    }

    fun loginWithGoogle(idToken: String): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.loginWithGoogle(idToken) }
        _uiState.update {
            it.copy(
                authUser = resp.user,
                authUserEmail = resp.user.email,
                tokenUsage = resp.tokenUsage ?: it.tokenUsage,
                statusMessage = "Signed in with Google (${resp.user.email}).",
            )
        }
    }

    fun logout(): Job = launchAction {
        try {
            withContext(ioDispatcher) { apiClient.logout() }
        } finally {
            apiClient.clearSession()
            clearOnlineSessionState("Signed out.")
        }
    }

    fun refreshMe(): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.me() }
        _uiState.update {
            it.copy(
                authUser = resp.user,
                authUserEmail = resp.user.email,
                tokenUsage = resp.tokenUsage ?: it.tokenUsage,
            )
        }
    }

    fun deleteAccount(): Job = launchAction {
        val deleted = withContext(ioDispatcher) { apiClient.deleteAccount() }
        if (deleted) {
            clearOnlineSessionState("Account deleted.")
        } else {
            _uiState.update { it.copy(errorMessage = "Account deletion was not confirmed by server.") }
        }
    }

    // ------------------------------------------------------------------
    // Online Web Parity — Settings (BYOK Vault & Remote GCS)
    // ------------------------------------------------------------------
    fun refreshApiKeys(): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.listApiKeys() }
        _uiState.update { it.copy(apiKeys = resp.slots) }
    }

    fun saveApiKey(
        provider: String,
        apiKey: String? = null,
        slotId: String? = null,
        priority: Int = 1,
        modelChain: List<String> = emptyList(),
        baseUrl: String? = null,
        isActive: Boolean = true,
    ): Job = launchAction {
        val upserted = withContext(ioDispatcher) {
            apiClient.upsertApiKey(
                provider = provider,
                apiKey = apiKey,
                slotId = slotId,
                priority = priority,
                modelChain = modelChain,
                baseUrl = baseUrl,
                isActive = isActive,
            )
        }
        val listed = withContext(ioDispatcher) { apiClient.listApiKeys() }
        val slots = listed.slots.ifEmpty { listOf(upserted.slot) }
        _uiState.update {
            it.copy(
                apiKeys = slots,
                statusMessage = "Saved API key slot (${upserted.slot.provider}).",
            )
        }
    }

    fun testApiKey(slotId: String): Job = launchAction {
        val res = withContext(ioDispatcher) { apiClient.testApiKey(slotId) }
        val ok = res["ok"] == true
        val provider = res["provider"]?.toString() ?: "provider"
        val latency = res["latency_ms"]?.toString()
        _uiState.update {
            if (ok) {
                val suffix = if (latency != null) " (${latency}ms)" else ""
                it.copy(statusMessage = "API key ping OK for $provider$suffix.")
            } else {
                it.copy(errorMessage = res["detail"]?.toString() ?: "API key test failed.")
            }
        }
    }

    fun deleteApiKey(slotId: String): Job = launchAction {
        withContext(ioDispatcher) { apiClient.deleteApiKey(slotId) }
        val listed = withContext(ioDispatcher) { apiClient.listApiKeys() }
        _uiState.update {
            it.copy(
                apiKeys = listed.slots,
                statusMessage = "Deleted API key slot.",
            )
        }
    }

    fun refreshRemoteGcsConfig(): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.getGcsSettings() }
        _uiState.update {
            it.copy(
                remoteGcsConfig = resp.config,
                remoteGcsLeastPrivilegeNote = resp.leastPrivilegeNote ?: resp.config?.leastPrivilegeNote,
            )
        }
    }

    fun saveRemoteGcsConfig(
        bucketName: String,
        prefix: String = "",
        authMode: String = "service_account",
        serviceAccountJson: String? = null,
        oauthRefreshToken: String? = null,
    ): Job = launchAction {
        val resp = withContext(ioDispatcher) {
            apiClient.saveGcsSettings(
                bucketName = bucketName,
                prefix = prefix,
                authMode = authMode,
                serviceAccountJson = serviceAccountJson,
                oauthRefreshToken = oauthRefreshToken,
            )
        }
        _uiState.update {
            it.copy(
                remoteGcsConfig = resp.config,
                remoteGcsLeastPrivilegeNote = resp.leastPrivilegeNote ?: it.remoteGcsLeastPrivilegeNote,
                statusMessage = "Saved remote GCS bucket configuration.",
            )
        }
    }

    fun testRemoteGcsConfig(): Job = launchAction {
        val dto = withContext(ioDispatcher) { apiClient.testGcsConnection() }
        _uiState.update {
            if (dto.ok == false) {
                it.copy(remoteGcsConfig = dto, errorMessage = "Remote GCS connection test failed.")
            } else {
                it.copy(remoteGcsConfig = dto, statusMessage = "Remote GCS connection verified.")
            }
        }
    }

    // ------------------------------------------------------------------
    // Online Web Parity — Jobs & Blueprint Uploads
    // ------------------------------------------------------------------
    fun refreshRemoteJobs(): Job = launchAction {
        val resp = withContext(ioDispatcher) { apiClient.listJobs() }
        _uiState.update { it.copy(remoteJobs = resp.jobs) }
    }

    fun uploadBlueprints(
        files: List<UploadFilePart>,
        autoRun: Boolean = true,
        sheetRoles: Map<String, String> = emptyMap(),
    ): Job = launchAction {
        if (files.isEmpty()) {
            _uiState.update { it.copy(errorMessage = "Select at least one drawing file (.pdf, .dxf, or image).") }
            return@launchAction
        }
        if (autoRun && !_uiState.value.privacyAccepted) {
            _uiState.update {
                it.copy(errorMessage = "Please accept the DPDP Privacy Notice before running AI blueprint extraction.")
            }
            return@launchAction
        }
        val roleList = if (sheetRoles.isNotEmpty()) {
            files.map { sheetRoles[it.fileName] ?: "UNKNOWN" }
        } else {
            null
        }
        val detail = withContext(ioDispatcher) {
            apiClient.uploadJob(files = files, autoRun = autoRun, sheetRoles = roleList)
        }
        val updatedJobs = listOf(detail.job) + _uiState.value.remoteJobs.filterNot { it.id == detail.job.id }
        _uiState.update {
            it.copy(
                remoteJobs = updatedJobs,
                activeRemoteJob = detail,
                remoteRows = detail.rows,
                selectedRowId = detail.rows.firstOrNull()?.rowId,
                selectedCropPngBytes = null,
                selectedPagePngBytes = null,
                remoteCalcResult = null,
                remoteAdvisoryMd = detail.advisoryMarkdown,
                stage4CBlockedReason = null,
                statusMessage = "Uploaded blueprint packet (${detail.job.id}).",
            )
        }
    }

    fun selectRemoteJob(jobId: String): Job = launchAction {
        val detail = withContext(ioDispatcher) { apiClient.getJobDetail(jobId) }
        _uiState.update {
            it.copy(
                activeRemoteJob = detail,
                remoteRows = detail.rows,
                selectedRowId = detail.rows.firstOrNull()?.rowId,
                selectedCropPngBytes = null,
                selectedPagePngBytes = null,
                remoteCalcResult = null,
                remoteAdvisoryMd = detail.advisoryMarkdown,
                stage4CBlockedReason = detail.signoff?.takeIf { s -> !s.isValid }?.invalidatedReason,
                statusMessage = "Opened job ${detail.job.id}.",
            )
        }
    }

    fun resumeRemoteJob(jobId: String): Job = launchAction {
        val resumed = withContext(ioDispatcher) { apiClient.resumeJob(jobId) }
        _uiState.update { state ->
            val currentActive = state.activeRemoteJob
            val updatedActive = if (currentActive != null && currentActive.job.id == resumed.jobId) {
                currentActive.copy(
                    job = currentActive.job.copy(
                        status = resumed.status,
                        activeStage = resumed.activeStage,
                        verifierStatus = resumed.verifierStatus,
                    ),
                    rows = resumed.rows,
                    pages = resumed.pages,
                    isCodeWarnings = resumed.isCodeWarnings,
                    stage5Unlocked = false,
                    signoff = currentActive.signoff?.copy(
                        isValid = false,
                        invalidatedReason = "STAGE3_EDITED",
                    ),
                    boqSummary = null,
                    advisoryMarkdown = null,
                )
            } else {
                JobDetailResponse(
                    job = JobSummaryDto(
                        id = resumed.jobId,
                        status = resumed.status,
                        activeStage = resumed.activeStage,
                        verifierStatus = resumed.verifierStatus,
                    ),
                    rows = resumed.rows,
                    pages = resumed.pages,
                    isCodeWarnings = resumed.isCodeWarnings,
                    stage5Unlocked = false,
                )
            }
            state.copy(
                activeRemoteJob = updatedActive,
                remoteRows = resumed.rows,
                selectedRowId = resumed.rows.firstOrNull()?.rowId,
                selectedCropPngBytes = null,
                selectedPagePngBytes = null,
                remoteCalcResult = null,
                remoteAdvisoryMd = null,
                stage4CBlockedReason = null,
                statusMessage = "Resumed job ${resumed.jobId} (${resumed.status}).",
            )
        }
    }

    fun deleteRemoteJob(jobId: String): Job = launchAction {
        val deleted = withContext(ioDispatcher) { apiClient.deleteJob(jobId) }
        if (deleted) {
            _uiState.update { state ->
                val isCurrent = state.activeRemoteJob?.job?.id == jobId
                state.copy(
                    remoteJobs = state.remoteJobs.filterNot { it.id == jobId },
                    activeRemoteJob = if (isCurrent) null else state.activeRemoteJob,
                    remoteRows = if (isCurrent) emptyList() else state.remoteRows,
                    selectedRowId = if (isCurrent) null else state.selectedRowId,
                    selectedCropPngBytes = if (isCurrent) null else state.selectedCropPngBytes,
                    selectedPagePngBytes = if (isCurrent) null else state.selectedPagePngBytes,
                    remoteCalcResult = if (isCurrent) null else state.remoteCalcResult,
                    remoteAdvisoryMd = if (isCurrent) null else state.remoteAdvisoryMd,
                    statusMessage = "Deleted job $jobId.",
                )
            }
        }
    }

    // ------------------------------------------------------------------
    // Online Web Parity — Stage 3 Inspector & Row Actions
    // ------------------------------------------------------------------
    fun selectRemoteRow(rowId: String): Job = launchAction {
        _uiState.update { it.copy(selectedRowId = rowId, selectedCropPngBytes = null) }
        val jobId = _uiState.value.activeRemoteJob?.job?.id ?: return@launchAction
        try {
            val bytes = withContext(ioDispatcher) { apiClient.getRowCropPng(jobId, rowId) }
            _uiState.update { state ->
                if (state.selectedRowId == rowId && state.activeRemoteJob?.job?.id == jobId) {
                    state.copy(selectedCropPngBytes = bytes)
                } else {
                    state
                }
            }
        } catch (exc: ApiException) {
            if (exc.statusCode == 404) {
                _uiState.update { state ->
                    if (state.selectedRowId == rowId) state.copy(selectedCropPngBytes = null) else state
                }
            } else {
                throw exc
            }
        }
    }

    fun loadRowCropPng(rowId: String, zoom: Int = 100, padPx: Int = 48): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val bytes = withContext(ioDispatcher) {
            apiClient.getRowCropPng(jobId = jobId, rowId = rowId, zoom = zoom, padPx = padPx)
        }
        _uiState.update {
            it.copy(
                selectedRowId = rowId,
                selectedCropPngBytes = bytes,
            )
        }
    }

    fun loadPageImagePng(sourceFile: String? = null, pageNumber: Int = 1): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val bytes = withContext(ioDispatcher) {
            apiClient.fetchPageImageBytes(jobId = jobId, sourceFile = sourceFile, pageNumber = pageNumber)
        }
        _uiState.update { it.copy(selectedPagePngBytes = bytes) }
    }

    fun editRemoteRow(rowId: String, updates: Map<String, Any?>): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) { apiClient.patchJobRow(jobId, rowId, updates) }
        applyRowMutationResponse(resp, "Updated row $rowId.")
    }

    fun acceptAiPatch(rowId: String, fieldName: String): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) {
            apiClient.patchJobRowAiAction(jobId, rowId, fieldName, "accept")
        }
        applyRowMutationResponse(resp, "Accepted AI suggestion for $fieldName on $rowId.")
    }

    fun revertAiPatch(rowId: String, fieldName: String): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) {
            apiClient.patchJobRowAiAction(jobId, rowId, fieldName, "revert")
        }
        applyRowMutationResponse(resp, "Reverted AI suggestion for $fieldName on $rowId.")
    }

    fun addRemoteRow(row: Map<String, Any?>): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) { apiClient.createJobRow(jobId, row) }
        applyRowMutationResponse(resp, "Added manual row (${resp.rowCount} total).")
    }

    fun splitRemoteRow(rowId: String, specs: List<Map<String, Any?>>): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) { apiClient.splitJobRow(jobId, rowId, specs) }
        applyRowMutationResponse(resp, "Split row $rowId.")
    }

    fun excludeRemoteRow(rowId: String, reason: String): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) { apiClient.excludeJobRow(jobId, rowId, reason) }
        applyRowMutationResponse(resp, "Excluded row $rowId.")
    }

    fun approveRemoteRow(rowId: String, ackFlag: Boolean = false): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) { apiClient.approveJobRow(jobId, rowId, ackFlag) }
        applyRowMutationResponse(resp, "Approved row $rowId.")
    }

    fun bulkApproveRemoteRows(): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) { apiClient.bulkApproveJobRows(jobId) }
        val skippedNote = if (resp.skippedRowIds.isNotEmpty()) {
            " (${resp.skippedRowIds.size} flagged rows skipped)"
        } else {
            ""
        }
        applyRowMutationResponse(resp, "Bulk approved verified rows$skippedNote.")
    }

    // ------------------------------------------------------------------
    // Online Web Parity — Stage 3 Sign-Off, Stage 4 Calculate, Stage 5
    // ------------------------------------------------------------------
    fun signOffRemoteJob(
        acknowledgedWarnings: List<String> = emptyList(),
        allowReviewAck: Boolean = false,
    ): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) {
            apiClient.signOffJob(jobId, acknowledgedWarnings, allowReviewAck)
        }
        _uiState.update { state ->
            val updatedDetail = state.activeRemoteJob?.let { detail ->
                detail.copy(
                    job = detail.job.copy(status = resp.status),
                    signoff = resp.signoff,
                )
            }
            state.copy(
                activeRemoteJob = updatedDetail,
                stage4CBlockedReason = null,
                statusMessage = "Signed off job $jobId.",
            )
        }
    }

    fun calculateRemoteJob(
        mixConfig: MixConfig? = null,
        projectName: String? = null,
    ): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) {
            apiClient.calculateJob(jobId, mixConfig, projectName)
        }
        val advisoryMd = (resp.advisoryReport?.get("markdown") as? String)
            ?: (resp.advisoryReport?.get("summary") as? String)
        val blockedReason = if (resp.signoffInvalidated || !resp.stage5Unlocked) {
            resp.signoff?.invalidatedReason
                ?: "Stage 4C baseline check invalidated sign-off or locked Stage 5."
        } else {
            null
        }
        _uiState.update { state ->
            val updatedDetail = state.activeRemoteJob?.let { detail ->
                detail.copy(
                    job = detail.job.copy(
                        status = resp.status,
                        baselineStatus = resp.baselineStatus,
                    ),
                    stage5Unlocked = resp.stage5Unlocked,
                    signoff = resp.signoff ?: detail.signoff,
                    baselineReport = resp.baselineReport ?: detail.baselineReport,
                    boqSummary = resp.boqResult ?: detail.boqSummary,
                    advisoryMarkdown = advisoryMd ?: detail.advisoryMarkdown,
                )
            }
            state.copy(
                activeRemoteJob = updatedDetail,
                remoteCalcResult = resp,
                remoteAdvisoryMd = advisoryMd ?: state.remoteAdvisoryMd,
                stage4CBlockedReason = blockedReason,
                errorMessage = blockedReason,
                statusMessage = if (blockedReason == null) {
                    "Calculation passed Stage 4C; Stage 5 unlocked."
                } else {
                    null
                },
            )
        }
    }

    fun syncRemoteJobGcs(action: String = "push"): Job = launchAction {
        val jobId = requireActiveRemoteJobId()
        val resp = withContext(ioDispatcher) { apiClient.syncJobGcs(jobId, action) }
        val requiresResign = resp.requiresWebResignoff == true || resp.signoffInvalidated == true
        _uiState.update { state ->
            val updatedDetail = if (requiresResign) {
                state.activeRemoteJob?.copy(
                    stage5Unlocked = false,
                    job = state.activeRemoteJob.job.copy(
                        status = resp.jobStatus ?: state.activeRemoteJob.job.status,
                    ),
                )
            } else {
                state.activeRemoteJob
            }
            state.copy(
                activeRemoteJob = updatedDetail,
                stage4CBlockedReason = if (requiresResign) {
                    "Pulled offline-edited bundle requires web re-sign-off."
                } else {
                    state.stage4CBlockedReason
                },
                statusMessage = "Remote GCS $action complete (${resp.objectUri ?: "${resp.count} object(s)"}).",
            )
        }
    }

    suspend fun downloadRemoteExport(artifact: String): Result<ByteArray> {
        val jobId = _uiState.value.activeRemoteJob?.job?.id
            ?: return Result.failure(IllegalStateException("No active remote job selected."))
        beginBusy(clearError = true)
        return try {
            val bytes = withContext(ioDispatcher) { apiClient.exportArtifact(jobId, artifact) }
            _uiState.update {
                it.copy(
                    statusMessage = "Downloaded $artifact (${bytes.size} bytes).",
                )
            }
            Result.success(bytes)
        } catch (ce: CancellationException) {
            throw ce
        } catch (exc: Throwable) {
            handleException(exc)
            Result.failure(exc)
        } finally {
            endBusy()
        }
    }

    fun saveRemoteJobToOfflineMode(jobId: String): Job = launchAction {
        val bytes = withContext(ioDispatcher) {
            apiClient.exportArtifact(jobId, "cqoffline_json")
        }
        val bundleJson = bytes.toString(Charsets.UTF_8)
        val entity = withContext(ioDispatcher) { repository.importCqOfflineBundle(bundleJson) }
        selectProjectNow(entity.projectId)
        _uiState.update {
            it.copy(
                statusMessage = "Saved remote job '$jobId' to Offline Mode (${entity.name}).",
            )
        }
    }

    // ------------------------------------------------------------------
    // Internal Helpers
    // ------------------------------------------------------------------
    private fun beginBusy(clearError: Boolean = true) {
        val count = activeBusyCount.incrementAndGet()
        _uiState.update {
            it.copy(
                isBusy = count > 0,
                errorMessage = if (clearError) null else it.errorMessage,
            )
        }
    }

    private fun endBusy() {
        val count = activeBusyCount.updateAndGet { current -> (current - 1).coerceAtLeast(0) }
        _uiState.update { it.copy(isBusy = count > 0) }
    }

    private fun launchAction(block: suspend () -> Unit): Job =
        viewModelScope.launch {
            beginBusy(clearError = true)
            try {
                block()
            } catch (ce: CancellationException) {
                throw ce
            } catch (exc: Throwable) {
                handleException(exc)
            } finally {
                endBusy()
            }
        }

    private fun handleException(exc: Throwable) {
        when (exc) {
            is ApiException -> {
                when (exc.statusCode) {
                    401 -> {
                        apiClient.clearSession()
                        clearOnlineSessionState(
                            statusMessage = null,
                            errorMessage = "Session expired or unauthorized (401): ${exc.detail}",
                        )
                    }
                    409 -> {
                        _uiState.update {
                            it.copy(
                                stage4CBlockedReason = exc.detail,
                                activeRemoteJob = it.activeRemoteJob?.copy(stage5Unlocked = false),
                                remoteCalcResult = null,
                                errorMessage = exc.detail,
                            )
                        }
                    }
                    else -> {
                        _uiState.update {
                            it.copy(
                                errorMessage = exc.detail.ifBlank { "Server error (${exc.statusCode})" },
                            )
                        }
                    }
                }
            }
            else -> {
                _uiState.update {
                    it.copy(
                        errorMessage = exc.message ?: "Unexpected error occurred.",
                    )
                }
            }
        }
    }

    private fun clearOnlineSessionState(
        statusMessage: String? = null,
        errorMessage: String? = null,
    ) {
        _uiState.update {
            it.copy(
                authUser = null,
                authUserEmail = null,
                apiKeys = emptyList(),
                remoteGcsConfig = null,
                remoteGcsLeastPrivilegeNote = null,
                tokenUsage = null,
                remoteJobs = emptyList(),
                activeRemoteJob = null,
                remoteRows = emptyList(),
                selectedRowId = null,
                selectedCropPngBytes = null,
                selectedPagePngBytes = null,
                remoteCalcResult = null,
                remoteAdvisoryMd = null,
                stage4CBlockedReason = null,
                statusMessage = statusMessage,
                errorMessage = errorMessage ?: it.errorMessage,
            )
        }
    }

    private fun applyRowMutationResponse(resp: com.civilquant.offline.data.remote.RowMutationResponse, message: String) {
        _uiState.update { state ->
            val invalidated = resp.auditCount > 0 || resp.rows != state.remoteRows
            val updatedDetail = state.activeRemoteJob?.let { detail ->
                detail.copy(
                    job = detail.job.copy(status = resp.status.ifBlank { detail.job.status }),
                    rows = resp.rows,
                    stage5Unlocked = if (invalidated) false else detail.stage5Unlocked,
                    signoff = if (invalidated) {
                        detail.signoff?.copy(
                            isValid = false,
                            invalidatedReason = "STAGE3_EDITED",
                        )
                    } else {
                        detail.signoff
                    },
                    boqSummary = if (invalidated) null else detail.boqSummary,
                    advisoryMarkdown = if (invalidated) null else detail.advisoryMarkdown,
                )
            }
            val nextSelected = state.selectedRowId?.takeIf { sel -> resp.rows.any { it.rowId == sel } }
                ?: resp.rows.firstOrNull()?.rowId
            state.copy(
                activeRemoteJob = updatedDetail,
                remoteRows = resp.rows,
                selectedRowId = nextSelected,
                remoteCalcResult = if (invalidated) null else state.remoteCalcResult,
                remoteAdvisoryMd = if (invalidated) null else state.remoteAdvisoryMd,
                statusMessage = message,
            )
        }
    }

    private fun requireActiveOfflineProject(): OfflineProjectRecord =
        _uiState.value.activeProject
            ?: throw IllegalStateException("No active offline project selected.")

    private fun requireActiveRemoteJobId(): String =
        _uiState.value.activeRemoteJob?.job?.id
            ?: throw IllegalStateException("No active remote job selected.")

    private suspend fun refreshActiveOfflineCalculation(projectId: String, message: String) {
        val calc = withContext(ioDispatcher) { repository.calculateAndVerifyProject(projectId) }
        val updatedRecord = loadProjectRecord(projectId)
            ?: throw IllegalStateException("Project '$projectId' not found.")
        val reportModel = pdfExporter.buildReportModel(updatedRecord, calc)
        val projects = withContext(ioDispatcher) { repository.listProjects() }
        _uiState.update {
            it.copy(
                projects = projects,
                activeProject = updatedRecord,
                calculationResult = calc,
                lastReportModel = reportModel,
                statusMessage = message,
            )
        }
    }

    private suspend fun loadProjectRecord(projectId: String): OfflineProjectRecord? =
        withContext(ioDispatcher) {
            val entity = repository.getProject(projectId) ?: return@withContext null
            val members = repository.getMembers(projectId)
            val mix = repository.getMixConfig(projectId)
            val signOff = repository.getSignOffStatus(projectId)
            OfflineProjectRecord(
                projectId = entity.projectId,
                jobId = entity.jobId,
                name = entity.name,
                sourceSnapshotSha256 = entity.sourceSnapshotSha256,
                requiresWebResignoff = entity.requiresWebResignoff || (signOff?.requiresWebResignoff == true),
                mixConfig = mix,
                members = members,
                signedBy = signOff?.signedBy,
                updatedAtEpochMs = entity.updatedAtEpochMs,
            )
        }

    private fun failPdf(message: String): Result<File> {
        _uiState.update { it.copy(errorMessage = message) }
        return Result.failure(IllegalStateException(message))
    }

    class Factory(
        private val repository: ProjectRepository,
        private val gcsSyncManager: GcsSyncManager,
        private val apiClient: CivilQuantApiClient,
        private val pdfExporter: BoqPdfExporter = BoqPdfExporter(),
        private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
    ) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T {
            require(modelClass.isAssignableFrom(BoqViewModel::class.java)) {
                "Unknown ViewModel class: ${modelClass.name}"
            }
            return BoqViewModel(
                repository = repository,
                gcsSyncManager = gcsSyncManager,
                apiClient = apiClient,
                pdfExporter = pdfExporter,
                ioDispatcher = ioDispatcher,
            ) as T
        }
    }

    companion object {
        fun factory(
            repository: ProjectRepository,
            gcsSyncManager: GcsSyncManager,
            apiClient: CivilQuantApiClient,
            pdfExporter: BoqPdfExporter = BoqPdfExporter(),
            ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
        ): ViewModelProvider.Factory = Factory(
            repository = repository,
            gcsSyncManager = gcsSyncManager,
            apiClient = apiClient,
            pdfExporter = pdfExporter,
            ioDispatcher = ioDispatcher,
        )
    }
}
