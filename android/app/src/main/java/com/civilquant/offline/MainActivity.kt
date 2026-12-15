package com.civilquant.offline

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Assessment
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.CloudUpload
import androidx.compose.material.icons.filled.DarkMode
import androidx.compose.material.icons.filled.LightMode
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.VerifiedUser
import androidx.compose.material3.AssistChip
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.civilquant.offline.data.local.CivilQuantDatabase
import com.civilquant.offline.data.remote.CivilQuantApiClient
import com.civilquant.offline.data.remote.GcsSyncManager
import com.civilquant.offline.data.repository.ProjectRepository
import com.civilquant.offline.data.repository.RoomProjectStore
import com.civilquant.offline.domain.AppMode
import com.civilquant.offline.domain.BoqViewModel
import com.civilquant.offline.export.BoqPdfExporter
import com.civilquant.offline.ui.CivilQuantTheme
import com.civilquant.offline.ui.DashboardScreen
import com.civilquant.offline.ui.LocalCivilQuantColors
import com.civilquant.offline.ui.ProjectListScreen
import com.civilquant.offline.ui.ResultsScreen
import com.civilquant.offline.ui.ReviewScreen
import com.civilquant.offline.ui.SettingsScreen

private enum class CivilQuantTab(
    val route: String,
    val label: String,
    val icon: ImageVector,
) {
    UPLOAD("upload", "Upload", Icons.Default.CloudUpload),
    INSPECT("inspect", "Inspect", Icons.Default.Build),
    AUDIT("audit", "Audit", Icons.Default.VerifiedUser),
    BOQ("boq", "BOQ", Icons.Default.Assessment),
    VAULT("vault", "Vault", Icons.Default.Settings),
}

class MainActivity : ComponentActivity() {

    private val database by lazy { CivilQuantDatabase.buildDatabase(applicationContext) }
    private val projectStore by lazy { RoomProjectStore(database.projectDao()) }
    private val gcsSyncManager by lazy { GcsSyncManager() }
    private val apiClient by lazy { CivilQuantApiClient(baseUrl = "http://10.0.2.2:8000") }
    private val repository by lazy {
        ProjectRepository(
            store = projectStore,
            gcsSyncManager = gcsSyncManager,
            apiClient = apiClient,
        )
    }
    private val pdfExporter by lazy { BoqPdfExporter() }

    private val viewModel: BoqViewModel by viewModels {
        BoqViewModel.factory(
            repository = repository,
            gcsSyncManager = gcsSyncManager,
            apiClient = apiClient,
            pdfExporter = pdfExporter,
        )
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            CivilQuantApp(viewModel = viewModel)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun CivilQuantApp(viewModel: BoqViewModel) {
    val uiState by viewModel.uiState.collectAsStateWithLifecycle()
    val navController = rememberNavController()
    val snackbarHostState = remember { SnackbarHostState() }

    LaunchedEffect(Unit) {
        viewModel.loadProjects()
    }

    LaunchedEffect(uiState.statusMessage) {
        val msg = uiState.statusMessage
        if (!msg.isNullOrBlank()) {
            snackbarHostState.showSnackbar(msg)
            viewModel.clearStatusMessage()
        }
    }

    fun navigateToTab(tab: CivilQuantTab) {
        navController.navigate(tab.route) {
            popUpTo(navController.graph.findStartDestination().id) {
                saveState = true
            }
            launchSingleTop = true
            restoreState = true
        }
    }

    CivilQuantTheme(darkTheme = uiState.isDarkTheme) {
        val statusColors = LocalCivilQuantColors.current
        val navBackStackEntry by navController.currentBackStackEntryAsState()
        val currentRoute = navBackStackEntry?.destination?.route ?: CivilQuantTab.UPLOAD.route

        Scaffold(
            snackbarHost = { SnackbarHost(snackbarHostState) },
            topBar = {
                Column {
                    TopAppBar(
                        colors = TopAppBarDefaults.topAppBarColors(
                            containerColor = MaterialTheme.colorScheme.surface,
                            titleContentColor = MaterialTheme.colorScheme.onSurface,
                        ),
                        title = {
                            Text(
                                text = "CivilQuant",
                                style = MaterialTheme.typography.titleLarge,
                                fontWeight = FontWeight.Bold,
                            )
                        },
                        actions = {
                            AssistChip(
                                onClick = {
                                    val nextMode = if (uiState.appMode == AppMode.ONLINE) AppMode.OFFLINE else AppMode.ONLINE
                                    viewModel.setAppMode(nextMode)
                                },
                                label = {
                                    Text(
                                        text = if (uiState.appMode == AppMode.ONLINE) "Online" else "Offline",
                                        style = MaterialTheme.typography.labelMedium,
                                        fontWeight = FontWeight.SemiBold,
                                    )
                                },
                            )
                            Spacer(Modifier.padding(horizontal = 2.dp))
                            IconButton(onClick = { viewModel.toggleTheme(!uiState.isDarkTheme) }) {
                                Icon(
                                    imageVector = if (uiState.isDarkTheme) Icons.Default.LightMode else Icons.Default.DarkMode,
                                    contentDescription = if (uiState.isDarkTheme) "Switch to Daylight Theme" else "Switch to Dark Theme",
                                )
                            }
                        },
                    )
                    if (uiState.isBusy) {
                        LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                    }
                    uiState.errorMessage?.let { err ->
                        Surface(
                            color = statusColors.errorContainer,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 12.dp, vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    text = err,
                                    color = statusColors.error,
                                    style = MaterialTheme.typography.bodySmall,
                                    modifier = Modifier.weight(1f),
                                )
                                TextButton(onClick = { viewModel.clearErrorMessage() }) {
                                    Text("Dismiss")
                                }
                            }
                        }
                    }
                }
            },
            bottomBar = {
                NavigationBar(containerColor = MaterialTheme.colorScheme.surface) {
                    CivilQuantTab.entries.forEach { tab ->
                        NavigationBarItem(
                            selected = currentRoute == tab.route,
                            onClick = { navigateToTab(tab) },
                            icon = { Icon(tab.icon, contentDescription = tab.label) },
                            label = { Text(tab.label) },
                        )
                    }
                }
            },
        ) { innerPadding ->
            NavHost(
                navController = navController,
                startDestination = CivilQuantTab.UPLOAD.route,
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding),
            ) {
                composable(CivilQuantTab.UPLOAD.route) {
                    ProjectListScreen(
                        uiState = uiState,
                        onSetAppMode = { viewModel.setAppMode(it) },
                        onPrivacyAcceptedChange = { viewModel.setPrivacyAccepted(it) },
                        onUploadBlueprints = { files, autoRun, roles ->
                            viewModel.uploadBlueprints(files, autoRun, roles)
                        },
                        onRefreshRemoteJobs = { viewModel.refreshRemoteJobs() },
                        onSelectRemoteJob = { viewModel.selectRemoteJob(it) },
                        onResumeRemoteJob = { viewModel.resumeRemoteJob(it) },
                        onDeleteRemoteJob = { viewModel.deleteRemoteJob(it) },
                        onSaveRemoteToOffline = { viewModel.saveRemoteJobToOfflineMode(it) },
                        onCreateOfflineProject = { name, mix -> viewModel.createProject(name, mix) },
                        onSelectOfflineProject = { viewModel.selectProject(it) },
                        onDeleteOfflineProject = { viewModel.deleteProject(it) },
                        onImportBundleJson = { viewModel.importBundleJson(it) },
                        onPullFromGcs = { cfg, jobId -> viewModel.pullFromGcs(cfg, jobId) },
                        onOpenInspectTab = { navigateToTab(CivilQuantTab.INSPECT) },
                        onOpenVaultTab = { navigateToTab(CivilQuantTab.VAULT) },
                    )
                }

                composable(CivilQuantTab.INSPECT.route) {
                    DashboardScreen(
                        uiState = uiState,
                        onSelectRemoteRow = { viewModel.selectRemoteRow(it) },
                        onLoadRowCropPng = { rowId, zoom -> viewModel.loadRowCropPng(rowId, zoom) },
                        onLoadPageImagePng = { src, page -> viewModel.loadPageImagePng(src, page) },
                        onEditRemoteRow = { rowId, updates -> viewModel.editRemoteRow(rowId, updates) },
                        onAcceptAiPatch = { rowId, field -> viewModel.acceptAiPatch(rowId, field) },
                        onRevertAiPatch = { rowId, field -> viewModel.revertAiPatch(rowId, field) },
                        onAddRemoteRow = { row -> viewModel.addRemoteRow(row) },
                        onSplitRemoteRow = { rowId, specs -> viewModel.splitRemoteRow(rowId, specs) },
                        onExcludeRemoteRow = { rowId, reason -> viewModel.excludeRemoteRow(rowId, reason) },
                        onApproveRemoteRow = { rowId, ack -> viewModel.approveRemoteRow(rowId, ack) },
                        onBulkApproveRemoteRows = { viewModel.bulkApproveRemoteRows() },
                        onUpdateMixConfig = { viewModel.updateMixConfig(it) },
                        onSaveMember = { viewModel.saveMember(it) },
                        onDeleteMember = { viewModel.deleteMember(it) },
                        onGoToUploadTab = { navigateToTab(CivilQuantTab.UPLOAD) },
                    )
                }

                composable(CivilQuantTab.AUDIT.route) {
                    ReviewScreen(
                        uiState = uiState,
                        onSignOffRemoteJob = { warnings, allowAck ->
                            viewModel.signOffRemoteJob(warnings, allowAck)
                        },
                        onRecalculateOffline = { viewModel.recalculate() },
                        onGoToUploadTab = { navigateToTab(CivilQuantTab.UPLOAD) },
                    )
                }

                composable(CivilQuantTab.BOQ.route) {
                    ResultsScreen(
                        uiState = uiState,
                        onCalculateRemoteJob = { mix, name -> viewModel.calculateRemoteJob(mix, name) },
                        onDownloadRemoteArtifact = { artifact -> viewModel.downloadRemoteExport(artifact) },
                        onSyncRemoteGcs = { action -> viewModel.syncRemoteJobGcs(action) },
                        onSaveRemoteToOffline = { jobId -> viewModel.saveRemoteJobToOfflineMode(jobId) },
                        onExportOfflinePdf = { file -> viewModel.exportPdf(file) },
                        onExportOfflineBundleJson = { viewModel.exportBundleJson() },
                        onPushOfflineGcs = { cfg -> viewModel.pushToGcs(cfg) },
                        onGoToUploadTab = { navigateToTab(CivilQuantTab.UPLOAD) },
                    )
                }

                composable(CivilQuantTab.VAULT.route) {
                    SettingsScreen(
                        uiState = uiState,
                        onSetServerUrl = { viewModel.setServerUrl(it) },
                        onSignup = { email, pw -> viewModel.signup(email, pw) },
                        onVerifyEmail = { token -> viewModel.verifyEmail(token) },
                        onLogin = { email, pw -> viewModel.login(email, pw) },
                        onForgotPassword = { email -> viewModel.forgotPassword(email) },
                        onResetPassword = { token, newPw -> viewModel.resetPassword(token, newPw) },
                        onLogout = { viewModel.logout() },
                        onRefreshMe = { viewModel.refreshMe() },
                        onDeleteAccount = { viewModel.deleteAccount() },
                        onRefreshApiKeys = { viewModel.refreshApiKeys() },
                        onSaveApiKey = { provider, apiKey, slotId, priority, modelChain, baseUrl, isActive ->
                            viewModel.saveApiKey(provider, apiKey, slotId, priority, modelChain, baseUrl, isActive)
                        },
                        onTestApiKey = { slotId -> viewModel.testApiKey(slotId) },
                        onDeleteApiKey = { slotId -> viewModel.deleteApiKey(slotId) },
                        onRefreshRemoteGcs = { viewModel.refreshRemoteGcsConfig() },
                        onSaveRemoteGcs = { bucket, prefix, mode, sa, oauth ->
                            viewModel.saveRemoteGcsConfig(bucket, prefix, mode, sa, oauth)
                        },
                        onTestRemoteGcs = { viewModel.testRemoteGcsConfig() },
                    )
                }
            }
        }
    }
}
