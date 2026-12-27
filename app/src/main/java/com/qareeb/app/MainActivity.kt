package com.qareeb.app

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.qareeb.app.data.ThemeMode
import com.qareeb.app.ui.CallScreen
import com.qareeb.app.ui.CallState
import com.qareeb.app.notify.KeepAlive
import com.qareeb.app.notify.Notifications
import com.qareeb.app.ui.ChatScreen
import com.qareeb.app.ui.ChatsScreen
import com.qareeb.app.ui.HomeScreen
import com.qareeb.app.ui.DevicesScreen
import com.qareeb.app.ui.DistanceInfoDialog
import com.qareeb.app.ui.OnboardingScreen
import com.qareeb.app.ui.Ask
import com.qareeb.app.ui.PERM_CAMERA
import com.qareeb.app.ui.PERM_MIC
import com.qareeb.app.ui.PERM_NOTIFICATIONS
import com.qareeb.app.ui.PermissionAsker
import com.qareeb.app.ui.isGranted
import com.qareeb.app.ui.openAppSettings
import com.qareeb.app.ui.WifiInfoScreen
import com.qareeb.app.ui.QareebTheme
import com.qareeb.app.ui.QareebViewModel
import com.qareeb.app.ui.SettingsScreen
import com.qareeb.app.ui.SsidProbeScreen
import com.qareeb.app.ui.SharedFoldersScreen
import com.qareeb.app.ui.AppBackground
import com.qareeb.app.ui.LocalResolvedMode
import com.qareeb.app.ui.isDarkMode
import com.qareeb.app.ui.themeBarColor
import com.qareeb.app.ui.Tab
import com.qareeb.app.ui.UiState

class MainActivity : ComponentActivity() {

    private val viewModel: QareebViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Notifications.ensureChannels(this)
        // The app stays reachable while it is in the background; the quiet notification that comes
        // with that is the cost, and it is the only way Android allows it.
        KeepAlive.start(this)
        setContent {
            val state by viewModel.state.collectAsState()
            QareebTheme(
                mode = state.settings.mode,
                accent = state.settings.accent,
                winterScene = state.settings.winterScene
            ) {
                ApplySystemBars()
                CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Rtl) {
                    QareebRoot(viewModel, state)
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        viewModel.setAppVisible(true)
    }

    override fun onStop() {
        viewModel.setAppVisible(false)
        super.onStop()
    }
}

/** Keeps the system bars in step with the theme that actually resolved, not the one chosen. */
@Composable
private fun ApplySystemBars() {
    val view = LocalView.current
    val dark = isDarkMode(LocalResolvedMode.current)
    val background = themeBarColor().toArgb()
    SideEffect {
        val window = (view.context as? Activity)?.window ?: return@SideEffect
        window.statusBarColor = background
        window.navigationBarColor = background
        val controller = WindowCompat.getInsetsController(window, view)
        controller.isAppearanceLightStatusBars = !dark
        controller.isAppearanceLightNavigationBars = !dark
    }
}

@Composable
private fun QareebRoot(viewModel: QareebViewModel, state: UiState) {
    val context = LocalContext.current

    // Nothing is asked at launch. Each feature asks for what it needs, right when it needs it:
    // first a line in the app saying why, then the system dialog. A refusal costs that one feature
    // and offers to ask again; the rest of the app keeps working.
    var asking by remember { mutableStateOf<Ask?>(null) }
    var denied by remember { mutableStateOf<Ask?>(null) }
    val launched = remember { mutableStateOf<Ask?>(null) }
    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { result ->
        val request = launched.value
        launched.value = null
        if (request != null) {
            if (result.values.all { it }) request.onGranted() else denied = request
        }
    }
    val asker = PermissionAsker(
        granted = { isGranted(context, it) },
        launch = { asking = it }
    )
    val micReason = stringResource(R.string.perm_reason_mic)
    val videoReason = stringResource(R.string.perm_reason_video)
    val notificationsReason = stringResource(R.string.perm_reason_notifications)

    val screen = when {
        state.call.state != CallState.Idle || state.call.failed -> "call"
        state.profile == null -> "onboarding"
        state.activePeerId != null -> "chat"
        state.ssidProbeOpen -> "probe"
        state.wifiInfoOpen -> "wifi"
        state.sharedFoldersOpen -> "shared"
        else -> "tab:${state.tab.name}"
    }

    // No transition at all: the screens swap instantly. A fade or a slide keeps two screens
    // drawing at the same time for the length of the animation, which is exactly when the stutter
    // showed, so the cheapest thing that still looks right is no animation.
    Box(modifier = Modifier.fillMaxSize()) {
        AppBackground(animate = state.call.state == CallState.Idle && !state.call.failed)
        val key = screen
        when {
            key == "call" -> CallScreen(
                call = state.call,
                rtc = viewModel.currentRtc(),
                onAccept = {
                    val video = state.call.video
                    asker.request(
                        if (video) listOf(PERM_MIC, PERM_CAMERA) else listOf(PERM_MIC),
                        if (video) videoReason else micReason
                    ) { viewModel.acceptCall() }
                },
                onDecline = viewModel::declineCall,
                onHangup = viewModel::endCall,
                onToggleMute = viewModel::toggleMute,
                onToggleSpeaker = viewModel::toggleSpeaker,
                onToggleVideo = {
                    if (state.call.videoEnabled) {
                        viewModel.toggleVideo()
                    } else {
                        asker.request(listOf(PERM_CAMERA), videoReason) { viewModel.toggleVideo() }
                    }
                },
                onSwitchCamera = viewModel::switchCamera
            )

            key == "onboarding" -> OnboardingScreen(onDone = viewModel::saveProfile)

            key == "shared" -> SharedFoldersScreen(
                folders = state.sharedFolders,
                receivedFolder = viewModel.downloadFolder,
                transferLine = state.transferLine,
                onAdd = viewModel::addSharedFolder,
                onRemove = viewModel::removeSharedFolder,
                onBack = viewModel::closeSharedFolders
            )

            key == "probe" -> SsidProbeScreen(onBack = viewModel::closeSsidProbe)

            key == "wifi" -> WifiInfoScreen(
                peers = state.devices,
                onBack = viewModel::closeWifiInfo,
                onOpenProbe = viewModel::openSsidProbe
            )

            key == "chat" -> Box(modifier = Modifier.fillMaxSize()) {
                ChatScreen(
                    state = state,
                    onBack = viewModel::closeChat,
                    onSend = viewModel::sendText,
                    onAttach = viewModel::sendAttachment,
                    onRetry = viewModel::retryConnection,
                    onAcceptFile = viewModel::acceptFile,
                    onDeclineFile = viewModel::declineFile
                )
            }

            else -> when (state.tab) {
                Tab.Home -> HomeScreen(
                    state = state,
                    localIp = viewModel.localIp,
                    deviceId = viewModel.deviceId,
                    onOpenChat = viewModel::openChat,
                    // Opening the network screen asks for nothing. Android keeps only the
                    // network name behind location, so the screen shows everything else and asks
                    // for location there, if and when he wants the name or a measurement.
                    onOpenWifiInfo = viewModel::openWifiInfo,
                    onTab = viewModel::selectTab
                )

                Tab.Devices -> DevicesScreen(
                    state = state,
                    onOpenChat = viewModel::openChat,
                    onRefresh = viewModel::refresh,
                    onShowDistanceInfo = viewModel::showDistanceInfo,
                    onVoiceCall = { id ->
                        asker.request(listOf(PERM_MIC), micReason) { viewModel.startCall(id) }
                    },
                    onVideoCall = { id ->
                        asker.request(listOf(PERM_MIC, PERM_CAMERA), videoReason) {
                            viewModel.startVideoCall(id)
                        }
                    },
                    onTab = viewModel::selectTab
                )

                Tab.Chats -> ChatsScreen(
                    state = state,
                    onOpenChat = viewModel::openChat,
                    onTab = viewModel::selectTab
                )

                Tab.Settings -> SettingsScreen(
                    settings = state.settings,
                    downloadFolder = viewModel.downloadFolder,
                    ftpRunning = state.ftpRunning,
                    ftpAddress = state.ftpAddress,
                    ftpUser = viewModel.ftpUser,
                    ftpPin = viewModel.ftpPin,
                    sharedFolderCount = state.sharedFolders.size,
                    trustedDevices = state.trustedDevices,
                    notificationsAllowed = PERM_NOTIFICATIONS == null ||
                        isGranted(context, PERM_NOTIFICATIONS),
                    onAskNotifications = {
                        val permission = PERM_NOTIFICATIONS
                        if (permission == null) {
                            viewModel.updateSettings(state.settings.copy(notificationsEnabled = true))
                        } else {
                            asker.request(listOf(permission), notificationsReason) {
                                viewModel.updateSettings(state.settings.copy(notificationsEnabled = true))
                            }
                        }
                    },
                    onChange = viewModel::updateSettings,
                    onToggleFtp = viewModel::setFtpEnabled,
                    onOpenSharedFolders = viewModel::openSharedFolders,
                    onRevokeTrust = viewModel::revokeTrust,
                    onClearHistory = viewModel::clearHistory,
                    onBack = { viewModel.selectTab(Tab.Home) }
                )
            }
        }
    }

    if (state.showDistanceInfo) {
        DistanceInfoDialog(onDismiss = { viewModel.showDistanceInfo(false) })
    }

    // One pairing question, once per device. After it is answered the device pulls with nothing
    // shown on the phone.
    val pairing = state.trustRequest
    if (pairing != null) {
        AlertDialog(
            onDismissRequest = { },
            title = { Text(stringResource(R.string.trust_title)) },
            text = {
                Column {
                    Text(stringResource(R.string.trust_body))
                    Spacer(modifier = Modifier.height(10.dp))
                    Text(pairing.name, fontWeight = FontWeight.SemiBold)
                    Text(
                        pairing.fingerprint,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 13.sp
                    )
                }
            },
            confirmButton = {
                TextButton(onClick = viewModel::approveTrust) {
                    Text(stringResource(R.string.trust_pair))
                }
            },
            dismissButton = {
                TextButton(onClick = viewModel::denyTrust) {
                    Text(stringResource(R.string.trust_later))
                }
            }
        )
    }

    // The line that explains a permission, shown before the system dialog ever appears.
    val pending = asking
    if (pending != null) {
        AlertDialog(
            onDismissRequest = { asking = null },
            title = { Text(stringResource(R.string.perm_dialog_title)) },
            text = { Text(pending.reason) },
            confirmButton = {
                TextButton(onClick = {
                    launched.value = pending
                    asking = null
                    permissionLauncher.launch(pending.permissions.toTypedArray())
                }) {
                    Text(stringResource(R.string.perm_allow))
                }
            },
            dismissButton = {
                TextButton(onClick = { asking = null }) {
                    Text(stringResource(R.string.perm_not_now))
                }
            }
        )
    }

    // A refusal is not a dead end: the feature says what it needs and where to change the answer.
    val refused = denied
    if (refused != null) {
        AlertDialog(
            onDismissRequest = { denied = null },
            title = { Text(stringResource(R.string.perm_denied_title)) },
            text = {
                Column {
                    Text(refused.reason)
                    Spacer(modifier = Modifier.height(10.dp))
                    Text(stringResource(R.string.perm_denied_body))
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    denied = null
                    launched.value = refused
                    permissionLauncher.launch(refused.permissions.toTypedArray())
                }) {
                    Text(stringResource(R.string.perm_retry))
                }
            },
            dismissButton = {
                TextButton(onClick = {
                    denied = null
                    openAppSettings(context)
                }) {
                    Text(stringResource(R.string.perm_open_settings))
                }
            }
        )
    }
}
