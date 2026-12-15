package com.civilquant.offline.data.local

import android.content.Context
import androidx.room.EntityInsertionAdapter
import androidx.room.EntityUpsertionAdapter
import androidx.room.RoomOpenHelper
import androidx.sqlite.db.SupportSQLiteDatabase
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.lang.reflect.Proxy

class RoomSchemaTest {

    private class RecordingSqliteDb(
        val executedSql: MutableList<String> = mutableListOf(),
    ) {
        val proxy: SupportSQLiteDatabase = Proxy.newProxyInstance(
            SupportSQLiteDatabase::class.java.classLoader,
            arrayOf(SupportSQLiteDatabase::class.java),
        ) { _, method, args ->
            when (method.name) {
                "execSQL" -> {
                    val sql = args?.firstOrNull() as? String
                    if (sql != null) {
                        executedSql += sql
                    }
                    null
                }
                "isOpen" -> true
                "inTransaction" -> false
                "getVersion" -> 5
                else -> when (method.returnType) {
                    java.lang.Boolean.TYPE -> false
                    java.lang.Integer.TYPE -> 0
                    java.lang.Long.TYPE -> 0L
                    java.lang.Float.TYPE -> 0f
                    java.lang.Double.TYPE -> 0.0
                    java.lang.Short.TYPE -> 0.toShort()
                    java.lang.Byte.TYPE -> 0.toByte()
                    java.lang.Character.TYPE -> '\u0000'
                    else -> null
                }
            }
        } as SupportSQLiteDatabase
    }

    private fun instantiateOpenHelperDelegate(): RoomOpenHelper.Delegate {
        val dbImpl = Class.forName("com.civilquant.offline.data.local.CivilQuantDatabase_Impl")
            .getDeclaredConstructor()
            .newInstance() as CivilQuantDatabase
        val delegateClass = Class.forName("com.civilquant.offline.data.local.CivilQuantDatabase_Impl\$1")
        val ctor = delegateClass.declaredConstructors.first()
        ctor.isAccessible = true
        return ctor.newInstance(dbImpl, 5) as RoomOpenHelper.Delegate
    }

    @Test
    fun roomKspGeneratesVersion5DatabaseAndAllFiveTablesWithForeignKeysAndIndices() {
        val daoImplClass = Class.forName("com.civilquant.offline.data.local.ProjectDao_Impl")
        assertTrue(ProjectDao::class.java.isAssignableFrom(daoImplClass))

        val delegate = instantiateOpenHelperDelegate()
        assertEquals(5, delegate.version)

        val recorder = RecordingSqliteDb()
        delegate.createAllTables(recorder.proxy)

        val joinedSql = recorder.executedSql.joinToString("\n")
        assertTrue("Missing projects table DDL", joinedSql.contains("CREATE TABLE IF NOT EXISTS `projects`"))
        assertTrue("Missing members table DDL", joinedSql.contains("CREATE TABLE IF NOT EXISTS `members`"))
        assertTrue(
            "members must have ON DELETE CASCADE FK to projects(projectId)",
            joinedSql.contains("FOREIGN KEY(`projectId`) REFERENCES `projects`(`projectId`) ON UPDATE NO ACTION ON DELETE CASCADE"),
        )
        assertTrue(
            "members must have index on projectId",
            joinedSql.contains("CREATE INDEX IF NOT EXISTS `index_members_projectId` ON `members` (`projectId`)"),
        )
        assertTrue("Missing signoff_status table DDL", joinedSql.contains("CREATE TABLE IF NOT EXISTS `signoff_status`"))
        assertTrue("Missing gcs_sync_config table DDL", joinedSql.contains("CREATE TABLE IF NOT EXISTS `gcs_sync_config`"))
        assertTrue("Missing sync_history table DDL", joinedSql.contains("CREATE TABLE IF NOT EXISTS `sync_history`"))
        assertTrue(
            "sync_history must have index on projectId",
            joinedSql.contains("CREATE INDEX IF NOT EXISTS `index_sync_history_projectId` ON `sync_history` (`projectId`)"),
        )

        val signoffCreate = recorder.executedSql.first { it.contains("CREATE TABLE IF NOT EXISTS `signoff_status`") }
        assertTrue(
            "signoff_status must have ON DELETE CASCADE FK to projects(projectId)",
            signoffCreate.contains("FOREIGN KEY(`projectId`) REFERENCES `projects`(`projectId`) ON UPDATE NO ACTION ON DELETE CASCADE"),
        )
    }

    @Test
    fun projectAndSignOffEntitiesDefaultRequiresWebResignoffToFalse() {
        val project = ProjectEntity(
            projectId = "proj-1",
            name = "Test Tower",
        )
        assertEquals("proj-1", project.projectId)
        assertEquals(null, project.jobId)
        assertEquals(null, project.sourceSnapshotSha256)
        assertFalse(
            "requiresWebResignoff must default to false",
            project.requiresWebResignoff,
        )
        assertEquals("{}", project.mixConfigJson)
        assertEquals("{}", project.projectMetaJson)

        val member = MemberEntity(
            id = "m-1",
            projectId = "proj-1",
            memberType = "beam",
        )
        assertEquals("", member.subtype)
        assertEquals(1.0, member.qty, 0.0)
        assertEquals(0, member.sortOrder)
        assertEquals("{}", member.payloadJson)

        val signOff = SignOffStatusEntity(projectId = "proj-1")
        assertFalse(signOff.requiresWebResignoff)
        assertFalse(signOff.baselinePassed)
        assertEquals(null, signOff.invalidatedReason)

        val gcs = GcsSyncConfigEntity()
        assertEquals(1, gcs.id)
        assertEquals("", gcs.bucketName)
        assertEquals("", gcs.prefix)

        val history = SyncHistoryEntity(
            projectId = "proj-1",
            direction = "push",
            objectUri = "gs://bucket/proj-1.cqoffline.json",
            status = "ok",
        )
        assertEquals(0L, history.id)
    }

    @Test
    fun migrationsChainContiguouslyFrom1To5AndExecuteValidDdl() {
        val migrations = listOf(
            CivilQuantDatabase.MIGRATION_1_2,
            CivilQuantDatabase.MIGRATION_2_3,
            CivilQuantDatabase.MIGRATION_3_4,
            CivilQuantDatabase.MIGRATION_4_5,
        )
        assertEquals(1 to 2, migrations[0].startVersion to migrations[0].endVersion)
        assertEquals(2 to 3, migrations[1].startVersion to migrations[1].endVersion)
        assertEquals(3 to 4, migrations[2].startVersion to migrations[2].endVersion)
        assertEquals(4 to 5, migrations[3].startVersion to migrations[3].endVersion)
        assertEquals(migrations, CivilQuantDatabase.ALL_MIGRATIONS.toList())

        val recorder = RecordingSqliteDb()
        migrations.forEach { it.migrate(recorder.proxy) }
        val sql = recorder.executedSql.joinToString("\n")
        assertTrue(sql.contains("ALTER TABLE projects ADD COLUMN jobId TEXT"))
        assertTrue(sql.contains("ALTER TABLE projects ADD COLUMN requiresWebResignoff INTEGER NOT NULL DEFAULT 0"))
        assertTrue(sql.contains("CREATE TABLE IF NOT EXISTS signoff_status"))
        assertTrue(sql.contains("CREATE TABLE IF NOT EXISTS gcs_sync_config"))
        assertTrue(sql.contains("CREATE TABLE IF NOT EXISTS sync_history"))
        assertTrue(sql.contains("CREATE INDEX IF NOT EXISTS index_sync_history_projectId ON sync_history(projectId)"))

        val daoMethod = CivilQuantDatabase::class.java.getDeclaredMethod("projectDao")
        assertEquals(ProjectDao::class.java, daoMethod.returnType)

        val builderMethod = CivilQuantDatabase.Companion::class.java
            .getDeclaredMethod("buildDatabase", Context::class.java)
        assertEquals(CivilQuantDatabase::class.java, builderMethod.returnType)
    }

    @Test
    fun projectDaoUsesRoomUpsertionAdaptersInsteadOfReplaceInsertAdapters() {
        val daoImplClass = Class.forName("com.civilquant.offline.data.local.ProjectDao_Impl")
        val upsertionFieldNames = daoImplClass.declaredFields
            .filter { EntityUpsertionAdapter::class.java.isAssignableFrom(it.type) }
            .map { it.name }
            .toSet()

        assertTrue(
            "ProjectEntity must use Room @Upsert (EntityUpsertionAdapter) to avoid CASCADE delete on replace; found=$upsertionFieldNames",
            upsertionFieldNames.any { it.contains("ProjectEntity") },
        )
        assertTrue(
            "MemberEntity must use Room @Upsert (EntityUpsertionAdapter); found=$upsertionFieldNames",
            upsertionFieldNames.any { it.contains("MemberEntity") },
        )
        assertTrue(
            "SignOffStatusEntity must use Room @Upsert (EntityUpsertionAdapter); found=$upsertionFieldNames",
            upsertionFieldNames.any { it.contains("SignOffStatusEntity") },
        )
        assertTrue(
            "GcsSyncConfigEntity must use Room @Upsert (EntityUpsertionAdapter); found=$upsertionFieldNames",
            upsertionFieldNames.any { it.contains("GcsSyncConfigEntity") },
        )

        val insertionFieldNames = daoImplClass.declaredFields
            .filter { EntityInsertionAdapter::class.java.isAssignableFrom(it.type) }
            .map { it.name }
        assertFalse(
            "ProjectEntity must NOT use EntityInsertionAdapter (INSERT OR REPLACE triggers ON DELETE CASCADE); found=$insertionFieldNames",
            insertionFieldNames.any { it.contains("ProjectEntity") },
        )
    }
}
