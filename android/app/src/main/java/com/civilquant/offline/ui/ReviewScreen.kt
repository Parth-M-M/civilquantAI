package com.civilquant.offline.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.VerifiedUser
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.civilquant.offline.domain.AppMode
import com.civilquant.offline.domain.BoqUiState
import java.util.Locale

@Composable
fun ReviewScreen(
    uiState: BoqUiState,
    onSignOffRemoteJob: (acknowledgedWarnings: List<String>, allowReviewAck: Boolean) -> Unit,
    onRecalculateOffline: () -> Unit,
    onGoToUploadTab: () -> Unit,
) {
    if (uiState.appMode == AppMode.ONLINE) {
        OnlineSignOffAndAuditView(
            uiState = uiState,
            onSignOffRemoteJob = onSignOffRemoteJob,
            onGoToUploadTab = onGoToUploadTab,
        )
    } else {
        OfflineBoundsAuditView(
            uiState = uiState,
            onRecalculateOffline = onRecalculateOffline,
            onGoToUploadTab = onGoToUploadTab,
        )
    }
}

@Composable
private fun OnlineSignOffAndAuditView(
    uiState: BoqUiState,
    onSignOffRemoteJob: (List<String>, Boolean) -> Unit,
    onGoToUploadTab: () -> Unit,
) {
    val detail = uiState.activeRemoteJob
    val statusColors = LocalCivilQuantColors.current

    if (detail == null) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(24.dp),
            contentAlignment = Alignment.Center,
        ) {
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text("No Online Job Selected", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Button(onClick = onGoToUploadTab) { Text("Select Job on Upload Tab") }
            }
        }
        return
    }

    val warningChecks = remember(detail.job.id, detail.isCodeWarnings) {
        mutableStateMapOf<String, Boolean>().apply {
            detail.isCodeWarnings.forEach { put(it, false) }
        }
    }
    var allowReviewAck by remember(detail.job.id) { mutableStateOf(false) }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            val signoff = detail.signoff
            val isSignedValid = signoff != null && signoff.isValid
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = if (isSignedValid) statusColors.okContainer.copy(alpha = 0.35f)
                    else MaterialTheme.colorScheme.surface,
                ),
                border = BorderStroke(
                    1.dp,
                    if (isSignedValid) statusColors.ok else MaterialTheme.colorScheme.outline.copy(alpha = 0.4f),
                ),
            ) {
                Column(
                    modifier = Modifier.padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Icon(
                            imageVector = if (isSignedValid) Icons.Default.VerifiedUser else Icons.Default.Lock,
                            contentDescription = null,
                            tint = if (isSignedValid) statusColors.ok else statusColors.warn,
                        )
                        Text(
                            text = "Stage 3 SHA-256 Sign-Off Gate (${detail.job.id})",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                        )
                    }

                    if (signoff != null) {
                        Text(
                            text = "Signed By: ${signoff.signedBy.ifBlank { "-" }} • Valid: ${signoff.isValid}",
                            style = MaterialTheme.typography.bodySmall,
                        )
                        Text(
                            text = "Snapshot SHA-256: ${signoff.snapshotSha256.take(24)}...",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        signoff.invalidatedReason?.let { reason ->
                            Text(
                                text = "Invalidated: $reason",
                                style = MaterialTheme.typography.bodySmall,
                                color = statusColors.error,
                            )
                        }
                    } else {
                        Text(
                            text = "Pending engineer sign-off before Stage 4/5 release.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    if (detail.isCodeWarnings.isNotEmpty()) {
                        Text(
                            text = "IS-Code Warnings Requiring Acknowledgement",
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.SemiBold,
                        )
                        detail.isCodeWarnings.forEach { warn ->
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Checkbox(
                                    checked = warningChecks[warn] == true,
                                    onCheckedChange = { warningChecks[warn] = it },
                                )
                                Text(warn, style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }

                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(checked = allowReviewAck, onCheckedChange = { allowReviewAck = it })
                        Text(
                            "Acknowledge remaining flagged rows (allow_review_ack)",
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }

                    Button(
                        onClick = {
                            val acked = warningChecks.filterValues { it }.keys.toList()
                            onSignOffRemoteJob(acked, allowReviewAck)
                        },
                        enabled = !uiState.isBusy,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("Sign Off Stage 3 Snapshot")
                    }
                }
            }
        }

        // Stage 4C Status
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                border = BorderStroke(
                    1.dp,
                    if (detail.stage5Unlocked) statusColors.ok else statusColors.warn,
                ),
            ) {
                Column(
                    modifier = Modifier.padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text(
                        text = "Stage 4C Bounds & Stage 5 Lock",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "Baseline Status: ${detail.job.baselineStatus} • Stage 5 Unlocked: ${detail.stage5Unlocked}",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    uiState.stage4CBlockedReason?.let { reason ->
                        Text(
                            text = "Blocked Reason: $reason",
                            style = MaterialTheme.typography.bodySmall,
                            color = statusColors.error,
                        )
                    }
                    detail.baselineReport?.let { rep ->
                        Text(
                            text = "Baseline Report Keys: ${rep.entries.joinToString(" | ") { "${it.key}=${it.value}" }}",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }

        if (detail.auditTrail.isNotEmpty()) {
            item {
                Text(
                    text = "Recent Manual Audit Trail (${detail.auditTrail.size})",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                )
            }
            items(detail.auditTrail, key = { it.auditId }) { entry ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                ) {
                    Column(modifier = Modifier.padding(10.dp)) {
                        Text(
                            text = "${entry.rowId} • ${entry.fieldName}: '${entry.oldVal}' -> '${entry.newVal}'",
                            style = MaterialTheme.typography.bodySmall,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = "By ${entry.editedBy} ${entry.editedAt ?: ""}",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }

        item { Spacer(Modifier.height(16.dp)) }
    }
}

@Composable
private fun OfflineBoundsAuditView(
    uiState: BoqUiState,
    onRecalculateOffline: () -> Unit,
    onGoToUploadTab: () -> Unit,
) {
    val active = uiState.activeProject
    val calc = uiState.calculationResult
    val statusColors = LocalCivilQuantColors.current

    if (active == null || calc == null) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(24.dp),
            contentAlignment = Alignment.Center,
        ) {
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text("No Offline Calculation Yet", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Button(onClick = onGoToUploadTab) { Text("Select Offline Project") }
            }
        }
        return
    }

    val report = calc.report

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (active.requiresWebResignoff || !calc.signoff.isValid) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = statusColors.warnContainer),
                    border = BorderStroke(1.dp, statusColors.warn),
                ) {
                    Text(
                        text = "requiresWebResignoff = true (${calc.signoff.invalidatedReason ?: "ANDROID_OFFLINE_EDIT"}). Stage 5 certification/export remains locked until re-signed on web or verified cleanly.",
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(12.dp),
                    )
                }
            }
        }

        item {
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = if (report.passed && report.stage5Unlocked) {
                        statusColors.okContainer.copy(alpha = 0.35f)
                    } else {
                        statusColors.errorContainer.copy(alpha = 0.35f)
                    },
                ),
                border = BorderStroke(
                    1.dp,
                    if (report.passed && report.stage5Unlocked) statusColors.ok else statusColors.error,
                ),
            ) {
                Column(
                    modifier = Modifier.padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text(
                        text = if (report.passed) "BaselineBoundsChecker: PASSED" else "BaselineBoundsChecker: FAILED",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold,
                        color = if (report.passed) statusColors.ok else statusColors.error,
                    )
                    Text(
                        text = "Stage 5 Unlocked: ${report.stage5Unlocked} • Conservation: ${report.conservationPassed} • Checked: ${report.checkedMembers} • Recalc Passes: ${report.recalcPasses}",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    OutlinedButton(onClick = onRecalculateOffline, enabled = !uiState.isBusy) {
                        Icon(Icons.Default.Refresh, contentDescription = null)
                        Spacer(Modifier.padding(horizontal = 3.dp))
                        Text("Recalculate & Verify")
                    }
                }
            }
        }

        // Baseline Volumes
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
            ) {
                Column(
                    modifier = Modifier.padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = "Baseline Member Volumes (m3)",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                    )
                    if (report.baselineVolumesM3.isEmpty()) {
                        Text("No member volumes computed.", style = MaterialTheme.typography.bodySmall)
                    } else {
                        report.baselineVolumesM3.forEach { (id, vol) ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Text(id, style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.SemiBold)
                                Text(String.format(Locale.US, "%.4f m3", vol), style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
            }
        }

        // Violations
        item {
            Text(
                text = "Violations (${report.violations.size})",
                style = MaterialTheme.typography.titleSmall,
                fontWeight = FontWeight.Bold,
            )
        }
        if (report.violations.isEmpty()) {
            item {
                Text(
                    "Zero Stage 4C bounds violations.",
                    style = MaterialTheme.typography.bodySmall,
                    color = statusColors.ok,
                )
            }
        } else {
            items(report.violations) { v ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = statusColors.errorContainer.copy(alpha = 0.4f)),
                    border = BorderStroke(1.dp, statusColors.error),
                ) {
                    Column(
                        modifier = Modifier.padding(10.dp),
                        verticalArrangement = Arrangement.spacedBy(2.dp),
                    ) {
                        Text(
                            text = "${v.code} • ${v.memberId ?: "-"} [${v.severity}]",
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = FontWeight.Bold,
                            color = statusColors.error,
                        )
                        Text(v.message, style = MaterialTheme.typography.bodySmall)
                        if (v.actual != null || v.expected != null) {
                            Text(
                                text = "Actual: ${v.actual} | Expected: ${v.expected}",
                                style = MaterialTheme.typography.labelSmall,
                            )
                        }
                    }
                }
            }
        }

        // Auto-patches applied
        item {
            Text(
                text = "Whitelisted Auto-Patches Applied (${report.patchesApplied.size})",
                style = MaterialTheme.typography.titleSmall,
                fontWeight = FontWeight.Bold,
            )
        }
        if (report.patchesApplied.isEmpty()) {
            item {
                Text(
                    "No auto-patches triggered.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        } else {
            items(report.patchesApplied) { p ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = statusColors.warnContainer.copy(alpha = 0.4f)),
                    border = BorderStroke(1.dp, statusColors.warn),
                ) {
                    Column(modifier = Modifier.padding(10.dp)) {
                        Text(
                            text = "${p.rule} • ${p.memberId}.${p.fieldName}: ${p.oldValue} -> ${p.newValue}",
                            style = MaterialTheme.typography.bodySmall,
                            fontWeight = FontWeight.SemiBold,
                        )
                        if (p.reason.isNotBlank()) {
                            Text(p.reason, style = MaterialTheme.typography.labelSmall)
                        }
                    }
                }
            }
        }

        item { Spacer(Modifier.height(16.dp)) }
    }
}
