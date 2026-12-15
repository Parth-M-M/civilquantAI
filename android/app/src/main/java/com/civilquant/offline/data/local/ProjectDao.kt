package com.civilquant.offline.data.local

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Transaction
import kotlinx.coroutines.flow.Flow

@Dao
interface ProjectDao {

    @Query("SELECT * FROM projects ORDER BY updatedAtEpochMs DESC")
    fun observeProjects(): Flow<List<ProjectEntity>>

    @Query("SELECT * FROM projects ORDER BY updatedAtEpochMs DESC")
    suspend fun listProjects(): List<ProjectEntity>

    @Query("SELECT * FROM projects WHERE projectId = :projectId LIMIT 1")
    suspend fun getProject(projectId: String): ProjectEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertProject(project: ProjectEntity)

    @Query("DELETE FROM projects WHERE projectId = :projectId")
    suspend fun deleteProject(projectId: String)

    @Query(
        "UPDATE projects SET requiresWebResignoff = :requiresResignoff, updatedAtEpochMs = :updatedAtEpochMs WHERE projectId = :projectId",
    )
    suspend fun updateRequiresWebResignoff(
        projectId: String,
        requiresResignoff: Boolean,
        updatedAtEpochMs: Long,
    )

    @Query("SELECT * FROM members WHERE projectId = :projectId ORDER BY sortOrder ASC, id ASC")
    fun observeMembersForProject(projectId: String): Flow<List<MemberEntity>>

    @Query("SELECT * FROM members WHERE projectId = :projectId ORDER BY sortOrder ASC, id ASC")
    suspend fun getMembersForProject(projectId: String): List<MemberEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertMember(member: MemberEntity)

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertMembers(members: List<MemberEntity>)

    @Query("DELETE FROM members WHERE id = :memberId")
    suspend fun deleteMember(memberId: String)

    @Query("DELETE FROM members WHERE projectId = :projectId")
    suspend fun deleteMembersForProject(projectId: String)

    @Query("SELECT * FROM signoff_status WHERE projectId = :projectId LIMIT 1")
    suspend fun getSignOffStatus(projectId: String): SignOffStatusEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertSignOffStatus(status: SignOffStatusEntity)

    @Query("DELETE FROM signoff_status WHERE projectId = :projectId")
    suspend fun deleteSignOffStatus(projectId: String)

    @Query("SELECT * FROM gcs_sync_config WHERE id = 1 LIMIT 1")
    suspend fun getGcsSyncConfig(): GcsSyncConfigEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertGcsSyncConfig(config: GcsSyncConfigEntity)

    @Query("SELECT * FROM sync_history WHERE projectId = :projectId ORDER BY syncedAtEpochMs DESC, id DESC")
    suspend fun getSyncHistoryForProject(projectId: String): List<SyncHistoryEntity>

    @Query("SELECT * FROM sync_history ORDER BY syncedAtEpochMs DESC, id DESC LIMIT :limit")
    suspend fun getRecentSyncHistory(limit: Int = 50): List<SyncHistoryEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertSyncHistory(entry: SyncHistoryEntity): Long

    @Transaction
    suspend fun replaceProjectWithMembers(
        project: ProjectEntity,
        members: List<MemberEntity>,
        signOffStatus: SignOffStatusEntity? = null,
    ) {
        upsertProject(project)
        deleteMembersForProject(project.projectId)
        if (members.isNotEmpty()) {
            upsertMembers(members)
        }
        if (signOffStatus != null) {
            upsertSignOffStatus(signOffStatus)
        }
    }
}
