package com.civilquant.offline.data.local

import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey

@Entity(tableName = "projects")
data class ProjectEntity(
    @PrimaryKey val projectId: String,
    val jobId: String? = null,
    val name: String,
    val sourceSnapshotSha256: String? = null,
    val requiresWebResignoff: Boolean = false,
    val mixConfigJson: String = "{}",
    val projectMetaJson: String = "{}",
    val updatedAtEpochMs: Long = 0L,
)

@Entity(
    tableName = "members",
    foreignKeys = [
        ForeignKey(
            entity = ProjectEntity::class,
            parentColumns = ["projectId"],
            childColumns = ["projectId"],
            onDelete = ForeignKey.CASCADE,
        ),
    ],
    indices = [Index(value = ["projectId"])],
)
data class MemberEntity(
    @PrimaryKey val id: String,
    val projectId: String,
    val memberType: String,
    val subtype: String = "",
    val qty: Double = 1.0,
    val concreteGrade: String? = null,
    val steelGrade: String? = null,
    val sortOrder: Int = 0,
    val payloadJson: String = "{}",
)

@Entity(
    tableName = "signoff_status",
    foreignKeys = [
        ForeignKey(
            entity = ProjectEntity::class,
            parentColumns = ["projectId"],
            childColumns = ["projectId"],
            onDelete = ForeignKey.CASCADE,
        ),
    ],
)
data class SignOffStatusEntity(
    @PrimaryKey val projectId: String,
    val signedBy: String? = null,
    val snapshotSha256: String? = null,
    val requiresWebResignoff: Boolean = false,
    val baselinePassed: Boolean = false,
    val invalidatedReason: String? = null,
    val updatedAtEpochMs: Long = 0L,
)

@Entity(tableName = "gcs_sync_config")
data class GcsSyncConfigEntity(
    @PrimaryKey val id: Int = 1,
    val bucketName: String = "",
    val prefix: String = "",
    val accessTokenPlaceholder: String = "",
    val updatedAtEpochMs: Long = 0L,
)

@Entity(
    tableName = "sync_history",
    indices = [Index(value = ["projectId"])],
)
data class SyncHistoryEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0L,
    val projectId: String,
    val direction: String,
    val objectUri: String,
    val status: String,
    val message: String = "",
    val syncedAtEpochMs: Long = 0L,
)
