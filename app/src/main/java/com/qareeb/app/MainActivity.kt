package com.qareeb.app

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.unit.LayoutDirection
import androidx.core.view.WindowCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.qareeb.app.data.ThemeMode
import com.qareeb.app.ui.CallScreen
import com.qareeb.app.ui.CallState
import com.qareeb.app.notify.Notifications
import com.qareeb.app.ui.ChatScreen
import com.qareeb.app.ui.ChatsScreen
import com.qareeb.app.ui.HomeScreen
import com.qareeb.app.ui.DevicesScreen
import com.qareeb.app.ui.DistanceInfoDialog
import com.qareeb.app.ui.OnboardingScreen
import com.qareeb.app.ui.PermissionsScreen
import com.qareeb.app.ui.REQUIRED_PERMISSIONS
import com.qareeb.app.ui.missingPermissions
import com.qareeb.app.ui.QareebTheme
import com.qareeb.app.ui.QareebViewModel
import com.qareeb.app.ui.SettingsScreen
import com.qareeb.app.ui.StarfieldBackground
import com.qareeb.app.ui.Tab
import com.qareeb.app.ui.UiState

class MainActivity : ComponentActivity() {

    private val viewModel: QareebViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Notifications.ensureChannels(this)
        setContent {
            val state by viewModel.state.collectAsState()
            QareebTheme(mode = state.settings.mode, accent = state.settings.accent) {
                ApplySystemBars(mode = state.settings.mode)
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

/** Keeps the system bars in step with the chosen theme and accent. */
@Composable
private fun ApplySystemBars(mode: ThemeMode) {
    val view = LocalView.current
    val systemDark = isSystemInDarkTheme()
    val dark = mode == ThemeMode.Dark || mode == ThemeMode.Space ||
        (mode == ThemeMode.System && systemDark)
    val background = MaterialTheme.colorScheme.background.toArgb()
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
    var missing by remember { mutableStateOf(missingPermissions(context)) }
    var asked by remember { mutableStateOf(false) }
    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { missing = missingPermissions(context) }

    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) missing = missingPermissions(context)
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    LaunchedEffect(Unit) {
        if (missing.isNotEmpty()) {
            asked = true
            permissionLauncher.launch(REQUIRED_PERMISSIONS.toTypedArray())
        }
    }

    // The app does not open until every permission it needs is granted.
    if (missing.isNotEmpty()) {
        PermissionsScreen(
            deniedBefore = asked,
            onRequest = {
                asked = true
                permissionLauncher.launch(REQUIRED_PERMISSIONS.toTypedArray())
            },
            onOpenSettings = {}
        )
        return
    }

    if (state.call.state != CallState.Idle || state.call.failed) {
        CallScreen(
            call = state.call,
            rtc = viewModel.currentRtc(),
            onAccept = viewModel::acceptCall,
            onDecline = viewModel::declineCall,
            onHangup = viewModel::endCall,
            onToggleMute = viewModel::toggleMute,
            onToggleVideo = viewModel::toggleVideo,
            onSwitchCamera = viewModel::switchCamera
        )
        return
    }

    if (state.profile == null) {
        OnboardingScreen(onDone = viewModel::saveProfile)
        return
    }

    if (state.activePeerId != null) {
        Box(modifier = Modifier.fillMaxSize()) {
            StarfieldBackground()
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
        return
    }

    when (state.tab) {
        Tab.Home -> HomeScreen(
            state = state,
            localIp = viewModel.localIp,
            onOpenChat = viewModel::openChat,
            onTab = viewModel::selectTab
        )

        Tab.Devices -> DevicesScreen(
            state = state,
            onOpenChat = viewModel::openChat,
            onRefresh = viewModel::refresh,
            onShowDistanceInfo = viewModel::showDistanceInfo,
            onVoiceCall = viewModel::startCall,
            onVideoCall = viewModel::startVideoCall,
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
            onChange = viewModel::updateSettings,
            onToggleFtp = viewModel::setFtpEnabled,
            onClearHistory = viewModel::clearHistory,
            onBack = { viewModel.selectTab(Tab.Home) }
        )
    }

    if (state.showDistanceInfo) {
        DistanceInfoDialog(onDismiss = { viewModel.showDistanceInfo(false) })
    }
}
