package com.qareeb.app.ui

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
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
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material.icons.rounded.VideocamOff
import androidx.compose.material.icons.rounded.VolumeDown
import androidx.compose.material.icons.rounded.VolumeUp
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.qareeb.app.R
import com.qareeb.app.core.WebRtcCall
import kotlinx.coroutines.delay
import org.webrtc.RendererCommon
import org.webrtc.SurfaceViewRenderer
import java.util.Locale

private val ScreenBlack = Color(0xFF000000)
private val ButtonFill = Color(0xFF2A2A2E)
private val EndRed = Color(0xFFFF3B30)
private val AcceptGreen = Color(0xFF34C759)

/**
 * The call screen: black, quiet, and only what the call can actually do.
 *
 * The name and the state sit at the top, aligned to the reading direction, so in Arabic they are on
 * the right and in English on the left without a second layout. Under them the buttons the app
 * really has: mute, speaker, camera, and end. Anything the phone cannot do is not shown as a
 * button that does nothing.
 *
 * A video call puts the other side's picture over the whole screen and this phone's camera small in
 * the corner, with the same buttons over the picture.
 */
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

    val stateLine = when {
        call.noAnswer -> stringResource(R.string.call_no_answer)
        call.failed -> stringResource(R.string.call_ended)
        call.state == CallState.Incoming -> stringResource(
            R.string.call_incoming_state,
            stringResource(if (call.video) R.string.call_kind_video else R.string.call_kind_voice)
        )

        call.connected -> stringResource(R.string.call_state_connected, formatDuration(elapsed))
        else -> stringResource(R.string.call_connecting)
    }

    val showRemote = call.video && call.state == CallState.Active && call.connected && rtc != null

    Box(modifier = Modifier.fillMaxSize().background(ScreenBlack)) {
        if (showRemote && rtc != null) {
            VideoView(rtc = rtc, local = false, modifier = Modifier.fillMaxSize())
            // A soft floor under the buttons so white icons stay readable over a bright picture.
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(
                        Brush.verticalGradient(
                            0.55f to Color.Transparent,
                            1f to Color.Black.copy(alpha = 0.82f)
                        )
                    )
            )
        }

        // Own camera, small, in the corner the reading direction ends at, clear of the name.
        if (showRemote && rtc != null && call.videoEnabled && rtc.hasLocalVideo) {
            Box(
                modifier = Modifier
                    .align(Alignment.TopEnd)
                    .padding(top = 210.dp, end = 24.dp)
                    .size(width = 96.dp, height = 136.dp)
                    .clip(RoundedCornerShape(16.dp))
                    .border(1.dp, Color.White.copy(alpha = 0.18f), RoundedCornerShape(16.dp))
            ) {
                VideoView(rtc = rtc, local = true, modifier = Modifier.fillMaxSize())
            }
        }

        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 24.dp, vertical = 40.dp),
            verticalArrangement = Arrangement.SpaceBetween
        ) {
            // Top block, at the reading edge.
            Column(modifier = Modifier.fillMaxWidth()) {
                Text(
                    text = call.peerName,
                    fontSize = 30.sp,
                    fontWeight = FontWeight.Light,
                    color = Color.White,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = stateLine,
                    fontSize = 15.sp,
                    color = Color.White.copy(alpha = 0.72f)
                )
            }

            // While it rings, the middle of the screen says what is happening without words.
            if (call.state == CallState.Incoming) {
                Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                    RingingBadge(video = call.video)
                }
            }

            Column(
                modifier = Modifier.fillMaxWidth(),
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                when (call.state) {
                    // Decline on the left, accept on the right, wherever the reading direction
                    // would otherwise put them: this order is the one people expect on a phone.
                    CallState.Incoming -> CompositionLocalProvider(
                        LocalLayoutDirection provides LayoutDirection.Ltr
                    ) {
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(72.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            RoundButton(
                                icon = Icons.Rounded.CallEnd,
                                label = stringResource(R.string.call_decline),
                                fill = EndRed,
                                diameter = 72.dp,
                                iconSize = 30.dp,
                                onClick = onDecline
                            )
                            RoundButton(
                                icon = Icons.Rounded.Call,
                                label = stringResource(R.string.call_accept),
                                fill = AcceptGreen,
                                diameter = 72.dp,
                                iconSize = 30.dp,
                                onClick = onAccept
                            )
                        }
                    }

                    else -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(20.dp),
                            verticalAlignment = Alignment.Top
                        ) {
                            RoundButton(
                                icon = if (call.muted) Icons.Rounded.MicOff else Icons.Rounded.Mic,
                                label = stringResource(R.string.call_mute),
                                fill = if (call.muted) Color.White else ButtonFill,
                                tint = if (call.muted) Color.Black else Color.White,
                                onClick = onToggleMute
                            )
                            RoundButton(
                                icon = if (call.speaker) {
                                    Icons.Rounded.VolumeUp
                                } else {
                                    Icons.Rounded.VolumeDown
                                },
                                label = stringResource(
                                    if (call.speaker) R.string.call_speaker else R.string.call_earpiece
                                ),
                                fill = if (call.speaker) Color.White else ButtonFill,
                                tint = if (call.speaker) Color.Black else Color.White,
                                onClick = onToggleSpeaker
                            )
                            if (call.video) {
                                RoundButton(
                                    icon = if (call.videoEnabled) {
                                        Icons.Rounded.Videocam
                                    } else {
                                        Icons.Rounded.VideocamOff
                                    },
                                    label = stringResource(R.string.call_video_toggle),
                                    fill = if (call.videoEnabled) Color.White else ButtonFill,
                                    tint = if (call.videoEnabled) Color.Black else Color.White,
                                    onClick = onToggleVideo
                                )
                            }
                            if (call.video && call.videoEnabled && rtc?.hasLocalVideo == true) {
                                RoundButton(
                                    icon = Icons.Rounded.Cameraswitch,
                                    label = stringResource(R.string.call_camera_flip),
                                    fill = ButtonFill,
                                    onClick = onSwitchCamera
                                )
                            }
                        }
                        Spacer(modifier = Modifier.height(26.dp))
                        // The end button sits alone and centred under the row, red, where the
                        // thumb goes for it.
                        RoundButton(
                            icon = Icons.Rounded.CallEnd,
                            label = stringResource(R.string.call_hangup),
                            fill = EndRed,
                            onClick = onHangup
                        )
                    }
                }
            }
        }
    }
}

/**
 * The ringing circle in the middle of an incoming call.
 *
 * A still ring with a soft glow that grows out of it and fades, once every one and a half seconds,
 * so the screen breathes with the sound instead of sitting there dead. A handset for a voice call,
 * a camera for a video one.
 */
@Composable
private fun RingingBadge(video: Boolean) {
    val transition = rememberInfiniteTransition(label = "ringing")
    val pulse by transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1500, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "pulse"
    )
    Box(modifier = Modifier.size(300.dp), contentAlignment = Alignment.Center) {
        // The glow: same circle, scaled out and faded as it goes.
        Box(
            modifier = Modifier
                .size(180.dp)
                .graphicsLayer {
                    val grow = 1f + 0.62f * pulse
                    scaleX = grow
                    scaleY = grow
                    alpha = (1f - pulse) * 0.55f
                }
                .background(Color.White.copy(alpha = 0.30f), CircleShape)
        )
        Box(
            modifier = Modifier
                .size(180.dp)
                .background(ButtonFill, CircleShape),
            contentAlignment = Alignment.Center
        ) {
            Icon(
                imageVector = if (video) Icons.Rounded.Videocam else Icons.Rounded.Call,
                contentDescription = null,
                tint = Color.White,
                modifier = Modifier.size(74.dp)
            )
        }
    }
}

/** One round button with its label under it: the shape every call app uses, and it reads at a glance. */
@Composable
private fun RoundButton(
    icon: ImageVector,
    label: String,
    fill: Color,
    tint: Color = Color.White,
    diameter: Dp = 66.dp,
    iconSize: Dp = 28.dp,
    onClick: () -> Unit
) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Box(
            modifier = Modifier
                .size(diameter)
                .clip(CircleShape)
                .background(fill)
                .clickable(onClick = onClick),
            contentAlignment = Alignment.Center
        ) {
            Icon(
                imageVector = icon,
                contentDescription = label,
                tint = tint,
                modifier = Modifier.size(iconSize)
            )
        }
        Spacer(modifier = Modifier.height(8.dp))
        Text(
            text = label,
            fontSize = 11.sp,
            color = Color.White.copy(alpha = 0.75f)
        )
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

private fun formatDuration(seconds: Long): String {
    val minutes = seconds / 60
    val rest = seconds % 60
    return String.format(Locale.US, "%02d:%02d", minutes, rest)
}
