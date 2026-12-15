package com.qareeb.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.unit.LayoutDirection
import com.qareeb.app.ui.ChatScreen
import com.qareeb.app.ui.DevicesScreen
import com.qareeb.app.ui.DistanceInfoDialog
import com.qareeb.app.ui.OnboardingScreen
import com.qareeb.app.ui.QareebTheme
import com.qareeb.app.ui.QareebViewModel

class MainActivity : ComponentActivity() {

    private val viewModel: QareebViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            QareebTheme {
                CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Rtl) {
                    QareebRoot(viewModel)
                }
            }
        }
    }
}

@Composable
private fun QareebRoot(viewModel: QareebViewModel) {
    val state by viewModel.state.collectAsState()

    if (state.profile == null) {
        OnboardingScreen(onDone = viewModel::saveProfile)
    } else if (state.activePeerId == null) {
        DevicesScreen(
            state = state,
            deviceId = viewModel.deviceId,
            onOpenChat = viewModel::openChat,
            onRefresh = viewModel::refresh,
            onShowDistanceInfo = viewModel::showDistanceInfo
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
