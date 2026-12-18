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
import com.qareeb.app.notify.Notifications
import com.qareeb.app.ui.ChatScreen
import com.qareeb.app.ui.ChatsScreen
import com.qareeb.app.ui.HomeScreen
import com.qareeb.app.ui.DevicesScreen
import com.qareeb.app.ui.DistanceInfoDialog
import com.qareeb.app.ui.OnboardingScreen
import com.qareeb.app.ui.PermissionsScreen
import com.qareeb.app.ui.OPTIONAL_PERMISSIONS
import com.qareeb.app.ui.REQUIRED_PERMISSIONS
import com.qareeb.app.ui.missingOptionalPermissions
import com.qareeb.app.ui.missingPermissions
import com.qareeb.app.ui.WifiInfoScreen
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
    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { missing = missingPermissions(context) }

    // Location is asked once and never gated on, so a refusal is not repeated at every launch.
    val prefs = remember {
        context.getSharedPreferences("qareeb_permissions", Context.MODE_PRIVATE)
    }
    var askedLocation by remember { mutableStateOf(prefs.getBoolean("asked_location", false)) }

    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) missing = missingPermissions(context)
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    // Ask the normal way, with the system dialogs, as soon as the app opens. The hard gate is the
    // microphone, the camera and notifications; location rides along in the same pass because the
    // network name needs it, and the app opens whether or not it is granted.
    LaunchedEffect(Unit) {
        val toAsk: List<String> = when {
            missing.isNotEmpty() -> REQUIRED_PERMISSIONS + OPTIONAL_PERMISSIONS
            !askedLocation && missingOptionalPermissions(context).isNotEmpty() -> OPTIONAL_PERMISSIONS
            else -> emptyList()
        }
        if (toAsk.isNotEmpty()) {
            if (!askedLocation) {
                askedLocation = true
                prefs.edit().putBoolean("asked_location", true).apply()
            }
            permissionLauncher.launch(toAsk.toTypedArray())
        }
    }

    val screen = when {
        missing.isNotEmpty() -> "permissions"
        state.call.state != CallState.Idle || state.call.failed -> "call"
        state.profile == null -> "onboarding"
        state.activePeerId != null -> "chat"
        state.wifiInfoOpen -> "wifi"
        else -> "tab:${state.tab.name}"
    }

    // No transition at all: the screens swap instantly. A fade or a slide keeps two screens
    // drawing at the same time for the length of the animation, which is exactly when the stutter
    // showed, so the cheapest thing that still looks right is no animation.
    Box(modifier = Modifier.fillMaxSize()) {
        StarfieldBackground(animate = state.call.state == CallState.Idle && !state.call.failed)
        val key = screen
        when {
            key == "permissions" -> PermissionsScreen()

            key == "call" -> CallScreen(
                call = state.call,
                rtc = viewModel.currentRtc(),
                onAccept = viewModel::acceptCall,
                onDecline = viewModel::declineCall,
                onHangup = viewModel::endCall,
                onToggleMute = viewModel::toggleMute,
                onToggleVideo = viewModel::toggleVideo,
                onSwitchCamera = viewModel::switchCamera
            )

            key == "onboarding" -> OnboardingScreen(onDone = viewModel::saveProfile)

            key == "wifi" -> WifiInfoScreen(onBack = viewModel::closeWifiInfo)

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
                    onOpenWifiInfo = viewModel::openWifiInfo,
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
                    trustedDevices = state.trustedDevices,
                    onChange = viewModel::updateSettings,
                    onToggleFtp = viewModel::setFtpEnabled,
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
}
