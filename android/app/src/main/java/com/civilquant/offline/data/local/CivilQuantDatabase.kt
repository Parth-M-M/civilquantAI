package com.civilquant.offline.data.local

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase

@Database(
    entities = [
        ProjectEntity::class,
        MemberEntity::class,
        SignOffStatusEntity::class,
        GcsSyncConfigEntity::class,
        SyncHistoryEntity::class,
    ],
    version = 5,
    exportSchema = false,
)
abstract class CivilQuantDatabase : RoomDatabase() {

    abstract fun projectDao(): ProjectDao

    companion object {
        const val DATABASE_NAME: String = "civilquant_offline.db"

        val MIGRATION_1_2: Migration = object : Migration(1, 2) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE projects ADD COLUMN jobId TEXT")
                db.execSQL("ALTER TABLE projects ADD COLUMN sourceSnapshotSha256 TEXT")
                db.execSQL("ALTER TABLE projects ADD COLUMN projectMetaJson TEXT NOT NULL DEFAULT '{}'")
                db.execSQL("ALTER TABLE members ADD COLUMN concreteGrade TEXT")
                db.execSQL("ALTER TABLE members ADD COLUMN steelGrade TEXT")
            }
        }

        val MIGRATION_2_3: Migration = object : Migration(2, 3) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE projects ADD COLUMN requiresWebResignoff INTEGER NOT NULL DEFAULT 0")
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS signoff_status (
                        projectId TEXT NOT NULL PRIMARY KEY,
                        signedBy TEXT,
                        snapshotSha256 TEXT,
                        requiresWebResignoff INTEGER NOT NULL DEFAULT 0,
                        baselinePassed INTEGER NOT NULL DEFAULT 0,
                        invalidatedReason TEXT,
                        updatedAtEpochMs INTEGER NOT NULL DEFAULT 0,
                        FOREIGN KEY(projectId) REFERENCES projects(projectId) ON DELETE CASCADE
                    )
                    """.trimIndent(),
                )
            }
        }

        val MIGRATION_3_4: Migration = object : Migration(3, 4) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS gcs_sync_config (
                        id INTEGER NOT NULL PRIMARY KEY,
                        bucketName TEXT NOT NULL DEFAULT '',
                        prefix TEXT NOT NULL DEFAULT '',
                        accessTokenPlaceholder TEXT NOT NULL DEFAULT '',
                        updatedAtEpochMs INTEGER NOT NULL DEFAULT 0
                    )
                    """.trimIndent(),
                )
            }
        }

        val MIGRATION_4_5: Migration = object : Migration(4, 5) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS sync_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        projectId TEXT NOT NULL,
                        direction TEXT NOT NULL,
                        objectUri TEXT NOT NULL,
                        status TEXT NOT NULL,
                        message TEXT NOT NULL DEFAULT '',
                        syncedAtEpochMs INTEGER NOT NULL DEFAULT 0
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_sync_history_projectId ON sync_history(projectId)",
                )
            }
        }

        val ALL_MIGRATIONS: Array<Migration> = arrayOf(
            MIGRATION_1_2,
            MIGRATION_2_3,
            MIGRATION_3_4,
            MIGRATION_4_5,
        )

        fun buildDatabase(context: Context): CivilQuantDatabase {
            return Room.databaseBuilder(
                context.applicationContext,
                CivilQuantDatabase::class.java,
                DATABASE_NAME,
            )
                .addMigrations(*ALL_MIGRATIONS)
                .build()
        }
    }
}
