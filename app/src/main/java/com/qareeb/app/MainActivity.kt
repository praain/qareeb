package com.qareeb.app

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.unit.LayoutDirection
import androidx.core.content.ContextCompat
import com.qareeb.app.data.ThemeMode
import com.qareeb.app.ui.CallScreen
import com.qareeb.app.ui.CallState
import com.qareeb.app.notify.Notifications
import com.qareeb.app.ui.ChatScreen
import com.qareeb.app.ui.DevicesScreen
import com.qareeb.app.ui.DistanceInfoDialog
import com.qareeb.app.ui.OnboardingScreen
import com.qareeb.app.ui.QareebTheme
import com.qareeb.app.ui.QareebViewModel
import com.qareeb.app.ui.UiState

class MainActivity : ComponentActivity() {

    private val viewModel: QareebViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Notifications.ensureChannels(this)
        setContent {
            val state by viewModel.state.collectAsState()
            val dark = when (state.settings.mode) {
                ThemeMode.System -> isSystemInDarkTheme()
                ThemeMode.Light -> false
                ThemeMode.Dark -> true
            }
            QareebTheme(darkTheme = dark, accent = state.settings.accent) {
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

@Composable
private fun QareebRoot(viewModel: QareebViewModel, state: UiState) {
    val context = LocalContext.current
    val micLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { }

    // Notifications first on Android 13+, then the microphone, one system dialog at a time.
    val notificationLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { micLauncher.launch(Manifest.permission.RECORD_AUDIO) }

    LaunchedEffect(Unit) {
        val micGranted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
        val needsNotifications = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.POST_NOTIFICATIONS
            ) != PackageManager.PERMISSION_GRANTED
        if (needsNotifications) {
            notificationLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else if (!micGranted) {
            micLauncher.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    if (state.call.state != CallState.Idle || state.call.failed) {
        CallScreen(
            call = state.call,
            onAccept = viewModel::acceptCall,
            onDecline = viewModel::declineCall,
            onHangup = viewModel::endCall,
            onToggleMute = viewModel::toggleMute
        )
        return
    }

    if (state.profile == null) {
        OnboardingScreen(onDone = viewModel::saveProfile)
    } else if (state.activePeerId == null) {
        DevicesScreen(
            state = state,
            deviceId = viewModel.deviceId,
            onOpenChat = viewModel::openChat,
            onRefresh = viewModel::refresh,
            onShowDistanceInfo = viewModel::showDistanceInfo,
            onSettings = viewModel::updateSettings,
            onVoiceCall = viewModel::startCall
        )
    } else {
        ChatScreen(
            state = state,
            onBack = viewModel::closeChat,
            onSend = viewModel::sendText,
            onAttach = viewModel::sendAttachment,
            onRetry = viewModel::retryConnection
        )
    }

    if (state.showDistanceInfo) {
        DistanceInfoDialog(onDismiss = { viewModel.showDistanceInfo(false) })
    }
}
