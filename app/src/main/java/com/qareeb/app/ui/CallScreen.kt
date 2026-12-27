package com.qareeb.app.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import android.graphics.BitmapFactory
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.Image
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
import androidx.compose.material.icons.rounded.VolumeUp
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.qareeb.app.R
import com.qareeb.app.core.WebRtcCall
import kotlinx.coroutines.delay
import org.webrtc.RendererCommon
import org.webrtc.SurfaceViewRenderer
import java.util.Locale
import kotlin.math.roundToInt

// The palette of the call screens, taken from the design pixel by pixel.
private val TopBlack = Color(0xFF04060B)
private val BottomBlack = Color(0xFF090D16)
private val DiscFill = Color(0xFF0B131D)
private val DiscRing = Color(0xFF60E0EA)
private val IconWhite = Color(0xFFEEFCFF)
private val SubGrey = Color(0xFF9CA8BA)
private val BadgeGrey = Color(0xFFB0BAC8)
private val DotGreen = Color(0xFF34D399)
private val EndRed = Color(0xFFEF4444)
private val AcceptGreen = Color(0xFF22C55E)
private val LabelGrey = Color(0xFFC6CEDA)
private val WordmarkGrey = Color(0xFF3E4856)

/**
 * The call screen.
 *
 * One system for both states: a deep gradient, a soft glow and a disc with the call icon on it, the
 * name under the disc, and the buttons at the bottom. While a call is ringing the disc breathes with
 * three chevrons rising over each button; once it is connected the disc shrinks to the top, they stop, and
 * the timer runs under the name.
 *
 * Everything is measured from the screen width, so the same numbers hold on a small phone and a big
 * one.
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
        call.limitReached -> stringResource(R.string.call_limit_reached)
        call.noAnswer -> stringResource(R.string.call_no_answer)
        call.failed -> stringResource(R.string.call_ended)
        call.state == CallState.Incoming -> stringResource(
            R.string.call_incoming_state,
            stringResource(if (call.video) R.string.call_kind_video else R.string.call_kind_voice)
        )

        call.connected -> stringResource(R.string.call_state_connected, formatDuration(elapsed))
        else -> stringResource(R.string.call_connecting)
    }

    // The receiving side says nothing between «رد» and the moment audio actually flows. Only the
    // side that dialled announces that it is connecting; the side that answered just waits, and
    // then the timer appears. A failure still speaks.
    val quietWhileConnecting = call.state == CallState.Active && !call.connected &&
        !call.failed && !call.noAnswer && !call.limitReached

    val ringing = call.state == CallState.Incoming
    val showRemote = call.video && call.state == CallState.Active && call.connected &&
        rtc?.hasRemoteVideo == true

    BoxWithConstraints(modifier = Modifier.fillMaxSize()) {
        val w = maxWidth
        val h = maxHeight
        val density = LocalDensity.current

        // The whole screen sits on one gradient, so the picture of a video call goes over it.
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(Brush.verticalGradient(listOf(TopBlack, BottomBlack)))
        )

        if (showRemote && rtc != null) {
            VideoView(rtc = rtc, local = false, modifier = Modifier.fillMaxSize())
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(
                        Brush.verticalGradient(
                            0.5f to Color.Transparent,
                            1f to Color.Black.copy(alpha = 0.86f)
                        )
                    )
            )
        }

        // The other device's picture, when it sent one: it takes the place of the disc.
        val avatar = remember(call.avatarPath) {
            call.avatarPath?.let { path -> runCatching { BitmapFactory.decodeFile(path) }.getOrNull() }
        }
        // The disc: big and breathing while it rings, small at the top once the call is up.
        val discDiameter = if (ringing) w * 0.52f else w * 0.26f
        val discY = if (ringing) h * 0.317f else h * 0.175f
        val iconSize = if (ringing) w * 0.28f else w * 0.14f
        val pulse by pulseProgress()

        if (!showRemote) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val cx = size.width / 2f
            val cy = size.height * (if (ringing) 0.317f else 0.175f)
            val centre = Offset(cx, cy)
            val radius = size.width * (if (ringing) 0.26f else 0.13f)

            // Two soft glows behind everything, then the disc's own halo.
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(Color(0xFF10304A).copy(alpha = 0.90f), Color.Transparent),
                    center = centre,
                    radius = size.width * 0.667f
                ),
                radius = size.width * 0.667f,
                center = centre
            )
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(Color(0xFF227C92).copy(alpha = 0.55f), Color.Transparent),
                    center = centre,
                    radius = size.width * 0.361f
                ),
                radius = size.width * 0.361f,
                center = centre
            )
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(Color(0xFF28C8DC).copy(alpha = 0.27f), Color.Transparent),
                    center = centre,
                    radius = radius * 1.35f
                ),
                radius = radius * 1.35f,
                center = centre
            )

            // The disc itself, or just its rim when a picture takes its place.
            if (avatar == null) {
                drawCircle(color = DiscFill, radius = radius, center = centre)
                drawCircle(
                    color = DiscRing.copy(alpha = 0.43f),
                    radius = radius,
                    center = centre,
                    style = Stroke(width = 3f)
                )
            } else {
                drawCircle(
                    color = DiscRing.copy(alpha = 0.25f),
                    radius = radius,
                    center = centre,
                    style = Stroke(width = 3f)
                )
            }
            // A thin highlight along the top edge, the way light catches a glass disc.
            drawArc(
                color = Color.White.copy(alpha = 0.20f),
                startAngle = 196f,
                sweepAngle = 148f,
                useCenter = false,
                topLeft = Offset(cx - radius, cy - radius),
                size = Size(radius * 2f, radius * 2f),
                style = Stroke(width = 5f, cap = StrokeCap.Round)
            )
        }

        if (avatar != null) {
            Image(
                bitmap = avatar.asImageBitmap(),
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier
                    .offset(x = w / 2 - discDiameter / 2, y = discY - discDiameter / 2)
                    .size(discDiameter)
                    .clip(CircleShape)
            )
        } else {
            Icon(
                imageVector = if (call.video) Icons.Rounded.Videocam else Icons.Rounded.Call,
                contentDescription = null,
                tint = IconWhite,
                modifier = Modifier
                    .offset(x = w / 2 - iconSize / 2, y = discY - iconSize / 2)
                    .size(iconSize)
            )
        }

        }

        // Own camera, small, over the other side's picture, and dragged to either side by finger.
        if (showRemote && rtc != null && call.videoEnabled && rtc.hasLocalVideo) {
            val previewW = w * 0.26f
            val previewH = w * 0.36f
            val margin = w * 0.04f
            val leftPx = with(density) { margin.toPx() }
            val rightPx = with(density) { (w - previewW - margin).toPx() }
            // Where it sits now, in pixels: it starts on the right and snaps to whichever edge is
            // nearer when the finger lifts.
            var previewX by remember(w) { mutableStateOf(rightPx) }
            Box(
                modifier = Modifier
                    .offset {
                        IntOffset(
                            previewX.roundToInt(),
                            (h * 0.045f).toPx().roundToInt()
                        )
                    }
                    .size(width = previewW, height = previewH)
                    .clip(RoundedCornerShape(14.dp))
                    .border(1.dp, Color.White.copy(alpha = 0.18f), RoundedCornerShape(14.dp))
                    .pointerInput(w) {
                        detectDragGestures(
                            onDrag = { change, amount ->
                                change.consume()
                                previewX = (previewX + amount.x).coerceIn(leftPx, rightPx)
                            },
                            onDragEnd = {
                                previewX = if (previewX < (leftPx + rightPx) / 2f) leftPx else rightPx
                            }
                        )
                    }
            ) {
                VideoView(rtc = rtc, local = true, modifier = Modifier.fillMaxSize())
            }
        }

        // Name and state.
        val nameSize = w * 0.093f
        val subSize = w * 0.044f
        Text(
            text = call.peerName,
            fontSize = (nameSize.value / density.fontScale).sp,
            fontWeight = FontWeight.Bold,
            color = Color.White,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            textAlign = TextAlign.Center,
            modifier = Modifier
                .offset(y = h * (if (ringing) 0.525f else 0.30f) - nameSize * 0.80f)
                .fillMaxWidth()
                .padding(horizontal = w * 0.06f)
        )
        if (!quietWhileConnecting) {
            Text(
                text = stateLine,
                fontSize = (subSize.value / density.fontScale).sp,
                color = SubGrey,
                textAlign = TextAlign.Center,
                modifier = Modifier
                    .offset(y = h * (if (ringing) 0.525f else 0.30f) + subSize * 0.55f)
                    .fillMaxWidth()
                    .padding(horizontal = w * 0.06f)
            )
        }

        // The last minute of a call says so, and counts down to zero.
        val remaining = CALL_MAX_SECONDS - elapsed.toInt()
        if (call.connected && !call.limitReached && remaining in 0..60) {
            Text(
                text = stringResource(R.string.call_limit_warning, formatDuration(remaining.toLong())),
                fontSize = (subSize * 0.85f).value.sp,
                color = BadgeGrey,
                textAlign = TextAlign.Center,
                modifier = Modifier
                    .offset(y = h * 0.30f + subSize * 2.10f)
                    .fillMaxWidth()
            )
        }

        // Buttons.
        val bigButton = w * 0.178f
        val smallButton = w * 0.150f
        val rowY = if (ringing) h * 0.79f else h * 0.68f

        if (call.limitReached) {
            CallButton(
                icon = Icons.Rounded.CallEnd,
                label = stringResource(R.string.call_hangup),
                fill = EndRed,
                diameter = bigButton,
                iconSize = w * 0.085f,
                onClick = onHangup,
                modifier = Modifier.offset(
                    x = w / 2 - bigButton / 2,
                    y = rowY - bigButton / 2
                )
            )
        } else if (ringing) {
            val chevronW = w * 0.072f
            val chevronStroke = w * 0.0097f
            val chevronGap = w * 0.0333f
            val chevronTravel = w * 0.039f
            val chevronH = chevronW * 0.55f
            val stackH = chevronH * 3 + chevronGap * 2 + chevronTravel
            // Three chevrons rising over each button, in the button's own colour: green over accept,
            // red over decline, staggered so the stack reads 100, 60 and 30 per cent.
            PulseChevrons(
                color = EndRed,
                chevronWidth = chevronW,
                stroke = chevronStroke,
                gap = chevronGap,
                travel = chevronTravel,
                progress = pulse,
                modifier = Modifier.offset(
                    x = w * 0.298f - chevronW / 2,
                    y = rowY - bigButton / 2 - bigButton * 0.40f - stackH
                )
            )
            PulseChevrons(
                color = AcceptGreen,
                chevronWidth = chevronW,
                stroke = chevronStroke,
                gap = chevronGap,
                travel = chevronTravel,
                progress = pulse,
                modifier = Modifier.offset(
                    x = w * 0.702f - chevronW / 2,
                    y = rowY - bigButton / 2 - bigButton * 0.40f - stackH
                )
            )
            CallButton(
                icon = Icons.Rounded.CallEnd,
                label = stringResource(R.string.call_decline),
                fill = EndRed,
                diameter = bigButton,
                iconSize = w * 0.085f,
                onClick = onDecline,
                modifier = Modifier.offset(
                    x = w * 0.298f - bigButton / 2,
                    y = rowY - bigButton / 2
                )
            )
            CallButton(
                icon = if (call.video) Icons.Rounded.Videocam else Icons.Rounded.Call,
                label = stringResource(R.string.call_accept),
                fill = AcceptGreen,
                diameter = bigButton,
                iconSize = w * 0.085f,
                onClick = onAccept,
                modifier = Modifier.offset(
                    x = w * 0.702f - bigButton / 2,
                    y = rowY - bigButton / 2
                )
            )
        } else {
            // The controls sit as one centred row. The flip button only exists while this phone's
            // camera is really sending, so the row closes up instead of leaving a hole.
            val flipShown = call.videoEnabled && call.cameras > 1
            val xs = if (flipShown) listOf(0.20f, 0.40f, 0.60f, 0.80f) else listOf(0.30f, 0.50f, 0.70f)
            val iconPx = w * 0.075f
            CallButton(
                icon = if (call.muted) Icons.Rounded.MicOff else Icons.Rounded.Mic,
                label = stringResource(R.string.call_mute),
                fill = if (call.muted) Color.White else DiscFill,
                tint = if (call.muted) Color.Black else Color.White,
                diameter = smallButton,
                iconSize = iconPx,
                onClick = onToggleMute,
                modifier = Modifier.offset(x = w * xs[0] - smallButton / 2, y = rowY - smallButton / 2)
            )
            CallButton(
                icon = Icons.Rounded.VolumeUp,
                label = stringResource(
                    if (call.speaker) R.string.call_speaker else R.string.call_earpiece
                ),
                fill = if (call.speaker) Color.White else DiscFill,
                tint = if (call.speaker) Color.Black else Color.White,
                diameter = smallButton,
                iconSize = iconPx,
                onClick = onToggleSpeaker,
                modifier = Modifier.offset(x = w * xs[1] - smallButton / 2, y = rowY - smallButton / 2)
            )
            // White only when this phone's camera is really sending: on a voice call it is the same
            // grey as the rest, and pressing it is what turns the call into a video call.
            val cameraOn = call.videoEnabled
            CallButton(
                icon = if (cameraOn) Icons.Rounded.Videocam else Icons.Rounded.VideocamOff,
                label = stringResource(R.string.call_video_toggle),
                fill = if (cameraOn) Color.White else DiscFill,
                tint = if (cameraOn) Color.Black else Color.White,
                diameter = smallButton,
                iconSize = iconPx,
                onClick = onToggleVideo,
                modifier = Modifier.offset(
                    x = w * xs[2] - smallButton / 2,
                    y = rowY - smallButton / 2
                )
            )
            if (flipShown) {
                CallButton(
                    icon = Icons.Rounded.Cameraswitch,
                    label = stringResource(R.string.call_camera_flip),
                    fill = DiscFill,
                    diameter = smallButton,
                    iconSize = iconPx,
                    onClick = onSwitchCamera,
                    modifier = Modifier.offset(
                        x = w * xs[3] - smallButton / 2,
                        y = rowY - smallButton / 2
                    )
                )
            }
            CallButton(
                icon = Icons.Rounded.CallEnd,
                label = stringResource(R.string.call_hangup),
                fill = EndRed,
                diameter = bigButton,
                iconSize = w * 0.085f,
                onClick = onHangup,
                modifier = Modifier.offset(
                    x = w / 2 - bigButton / 2,
                    y = h * 0.80f - bigButton / 2
                )
            )
        }

        // The wordmark, quiet, at the foot of the screen.
        Text(
            text = "QareeB",
            fontSize = ((w * 0.0333f).value / density.fontScale).sp,
            fontWeight = FontWeight.Bold,
            color = WordmarkGrey,
            textAlign = TextAlign.Center,
            modifier = Modifier
                .offset(y = h * 0.93f)
                .fillMaxWidth()
        )
    }
}

/** A steady pulse, in step with the ring: the chevrons ride it, nothing spins. */
@Composable
private fun pulseProgress(): androidx.compose.runtime.State<Float> {
    val transition = rememberInfiniteTransition(label = "ringing")
    return transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1400, easing = LinearEasing)
        ),
        label = "pulse"
    )
}

/**
 * Three chevrons above a ringing button.
 *
 * Each one drifts up and fades, then comes back at the foot of the stack; three of them a third of
 * a cycle apart, so the stack always reads as a wave going upward and never as a still shape.
 */
@Composable
private fun PulseChevrons(
    color: Color,
    chevronWidth: Dp,
    stroke: Dp,
    gap: Dp,
    travel: Dp,
    progress: Float,
    modifier: Modifier = Modifier
) {
    val height = chevronWidth * 0.55f * 3 + gap * 2 + travel
    Canvas(modifier = modifier.size(width = chevronWidth, height = height)) {
        val cw = size.width
        val ch = cw * 0.55f
        val gapPx = gap.toPx()
        val travelPx = travel.toPx()
        val strokePx = stroke.toPx()
        for (index in 0..2) {
            val t = (progress + index / 3f) % 1f
            val baseY = size.height - ch - index * (ch + gapPx) - t * travelPx
            val path = Path().apply {
                moveTo(strokePx / 2f, baseY + ch * 0.62f)
                lineTo(cw / 2f, baseY)
                lineTo(cw - strokePx / 2f, baseY + ch * 0.62f)
            }
            drawPath(
                path = path,
                color = color.copy(alpha = 1f - t),
                style = Stroke(width = strokePx, cap = StrokeCap.Round, join = StrokeJoin.Round)
            )
        }
    }
}

/** One round button with its label under it, and the soft glow of its own colour behind it. */
@Composable
private fun CallButton(
    icon: ImageVector,
    label: String,
    fill: Color,
    diameter: Dp,
    iconSize: Dp,
    onClick: () -> Unit,
    tint: Color = Color.White,
    enabled: Boolean = true,
    modifier: Modifier = Modifier
) {
    Box(modifier = modifier.size(width = diameter, height = diameter + 46.dp)) {
        Canvas(modifier = Modifier.size(diameter)) {
            val r = size.minDimension / 2f
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(fill.copy(alpha = 0.37f), Color.Transparent),
                    center = Offset(r, r),
                    radius = r * 1.30f
                ),
                radius = r * 1.30f,
                center = Offset(r, r)
            )
        }
        Box(
            modifier = Modifier
                .size(diameter)
                .clip(CircleShape)
                .background(fill)
                .clickable(enabled = enabled, onClick = onClick),
            contentAlignment = Alignment.Center
        ) {
            Icon(
                imageVector = icon,
                contentDescription = label,
                tint = tint,
                modifier = Modifier.size(iconSize)
            )
        }
        Text(
            text = label,
            fontSize = 13.sp,
            color = LabelGrey,
            textAlign = TextAlign.Center,
            maxLines = 1,
            modifier = Modifier
                .offset(x = -(diameter * 0.5f), y = diameter + 10.dp)
                .width(diameter * 2f)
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
    val m = seconds / 60
    val s = seconds % 60
    return String.format(Locale.US, "%02d:%02d", m, s)
}
