package com.qareeb.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material.icons.rounded.Cameraswitch
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material.icons.rounded.VideocamOff
import androidx.compose.material.icons.rounded.VolumeDown
import androidx.compose.material.icons.rounded.VolumeUp
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.qareeb.app.R
import com.qareeb.app.core.CallLog
import com.qareeb.app.core.WebRtcCall
import kotlinx.coroutines.delay
import org.webrtc.RendererCommon
import org.webrtc.SurfaceViewRenderer
import java.util.Locale

@Composable
fun CallScreen(
    call: CallUi,
    rtc: WebRtcCall?,
    onAccept: () -> Unit,
    onDecline: () -> Unit,
    onHangup: () -> Unit,
    onToggleMute: () -> Unit,
    onToggleSpeaker: () -> Unit,
    onToggleVideo: () -> Unit,
    onSwitchCamera: () -> Unit
) {
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    LaunchedEffect(call.state) {
        while (true) {
            now = System.currentTimeMillis()
            delay(1000)
        }
    }

    val elapsed = if (call.connected && call.startedAt > 0L) {
        ((now - call.startedAt) / 1000L).coerceAtLeast(0L)
    } else {
        0L
    }

    val status = when {
        call.failed -> stringResource(R.string.call_ended)
        call.state == CallState.Incoming ->
            stringResource(
                if (call.video) R.string.call_video_incoming_from else R.string.call_incoming_from,
                call.peerName
            )

        call.state == CallState.Outgoing || (call.state == CallState.Active && !call.connected) ->
            stringResource(R.string.call_connecting)

        else -> formatDuration(elapsed)
    }

    val showVideo = call.video && call.state == CallState.Active && rtc != null
    val remoteVisible = showVideo && call.connected

    Box(modifier = Modifier.fillMaxSize()) {
        if (showVideo && rtc != null && remoteVisible) {
            // The other phone fills the screen once media flows.
            VideoView(rtc = rtc, local = false, modifier = Modifier.fillMaxSize())
        }

        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 24.dp, vertical = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.SpaceBetween
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Spacer(modifier = Modifier.height(28.dp))
                if (!showVideo || !remoteVisible) {
                    Box(
                        modifier = Modifier
                            .size(112.dp)
                            .clip(CircleShape)
                            .background(MaterialTheme.colorScheme.primary.copy(alpha = 0.16f)),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Person,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.size(56.dp)
                        )
                    }
                    Spacer(modifier = Modifier.height(20.dp))
                }
                Text(
                    text = call.peerName,
                    style = MaterialTheme.typography.headlineSmall,
                    fontWeight = FontWeight.SemiBold,
                    color = Ink
                )
                Spacer(modifier = Modifier.height(8.dp))
                Text(
                    text = status,
                    style = MaterialTheme.typography.bodyMedium,
                    color = Ink.copy(alpha = 0.75f)
                )
                // What the call is doing, on the screen, while it does it. A call that rings and
                // then goes quiet leaves these lines as the only honest account of where it
                // stopped: invite in, answer out, tracks arrived, connection state.
                if (call.state != CallState.Incoming) {
                    CallTrace()
                }
            }

            if (showVideo && rtc != null && call.videoEnabled && rtc.hasLocalVideo) {
                // Own camera, small and mirrored, so he can see what the other side sees.
                Box(
                    modifier = Modifier
                        .align(Alignment.End)
                        .size(width = 104.dp, height = 148.dp)
                        .clip(RoundedCornerShape(18.dp))
                        .border(1.dp, MaterialTheme.colorScheme.primary.copy(alpha = 0.6f), RoundedCornerShape(18.dp))
                ) {
                    VideoView(rtc = rtc, local = true, modifier = Modifier.fillMaxSize())
                }
            }

            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                when (call.state) {
                    CallState.Incoming -> {
                        CallButton(
                            icon = Icons.Rounded.CallEnd,
                            label = stringResource(R.string.call_decline),
                            background = MaterialTheme.colorScheme.error,
                            onClick = onDecline
                        )
                        CallButton(
                            icon = Icons.Rounded.Call,
                            label = stringResource(R.string.call_accept),
                            background = OnlineGreen,
                            onClick = onAccept
                        )
                    }

                    CallState.Active -> {
                        CallButton(
                            icon = if (call.muted) Icons.Rounded.MicOff else Icons.Rounded.Mic,
                            label = stringResource(R.string.call_mute),
                            background = Ink.copy(alpha = 0.12f),
                            tint = Ink,
                            onClick = onToggleMute
                        )
                        CallButton(
                            icon = if (call.speaker) {
                                Icons.Rounded.VolumeUp
                            } else {
                                Icons.Rounded.VolumeDown
                            },
                            label = stringResource(
                                if (call.speaker) R.string.call_speaker else R.string.call_earpiece
                            ),
                            background = Ink.copy(alpha = 0.12f),
                            tint = if (call.speaker) {
                                MaterialTheme.colorScheme.primary
                            } else {
                                Ink
                            },
                            onClick = onToggleSpeaker
                        )
                        if (call.video && rtc?.hasLocalVideo == true) {
                            CallButton(
                                icon = if (call.videoEnabled) Icons.Rounded.Videocam else Icons.Rounded.VideocamOff,
                                label = stringResource(R.string.call_video_toggle),
                                background = Ink.copy(alpha = 0.12f),
                                tint = Ink,
                                onClick = onToggleVideo
                            )
                            if (call.videoEnabled) {
                                CallButton(
                                    icon = Icons.Rounded.Cameraswitch,
                                    label = stringResource(R.string.call_camera_flip),
                                    background = Ink.copy(alpha = 0.12f),
                                    tint = Ink,
                                    onClick = onSwitchCamera
                                )
                            }
                        }
                        CallButton(
                            icon = Icons.Rounded.CallEnd,
                            label = stringResource(R.string.call_hangup),
                            background = MaterialTheme.colorScheme.error,
                            onClick = onHangup
                        )
                    }

                    else -> CallButton(
                        icon = Icons.Rounded.CallEnd,
                        label = stringResource(R.string.call_hangup),
                        background = MaterialTheme.colorScheme.error,
                        onClick = onHangup
                    )
                }
            }
        }
    }
}

@Composable
private fun CallTrace() {
    val lines by CallLog.recent.collectAsState()
    if (lines.isEmpty()) return
    Spacer(modifier = Modifier.height(14.dp))
    Column(modifier = Modifier.fillMaxWidth()) {
        Text(
            text = stringResource(R.string.call_trace_title),
            style = MaterialTheme.typography.labelSmall,
            color = Ink.copy(alpha = 0.45f)
        )
        lines.takeLast(6).forEach { line ->
            Text(
                text = line,
                fontSize = 10.sp,
                fontFamily = FontFamily.Monospace,
                color = Ink.copy(alpha = 0.55f),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
private fun VideoView(rtc: WebRtcCall, local: Boolean, modifier: Modifier) {
    AndroidView(
        modifier = modifier,
        factory = { context ->
            SurfaceViewRenderer(context).apply {
                init(rtc.eglContext, null)
                setEnableHardwareScaler(true)
                setScalingType(RendererCommon.ScalingType.SCALE_ASPECT_FILL)
                setMirror(local)
                if (local) rtc.attachLocalRenderer(this) else rtc.attachRemoteRenderer(this)
            }
        },
        onRelease = { view ->
            if (local) rtc.detachLocalRenderer(view) else rtc.detachRemoteRenderer(view)
            view.release()
        }
    )
}

@Composable
private fun CallButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    background: Color,
    tint: Color = Ink,
    onClick: () -> Unit
) {
    FilledIconButton(
        onClick = onClick,
        modifier = Modifier.size(52.dp),
        colors = IconButtonDefaults.filledIconButtonColors(
            containerColor = background,
            contentColor = tint
        )
    ) {
        Icon(imageVector = icon, contentDescription = label, modifier = Modifier.size(24.dp))
    }
}

private fun formatDuration(seconds: Long): String {
    val minutes = seconds / 60
    val rest = seconds % 60
    return String.format(Locale.US, "%02d:%02d", minutes, rest)
}
