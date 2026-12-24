package com.qareeb.app.ui

import android.content.Context
import android.content.Intent
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.qareeb.app.R
import com.qareeb.app.core.Confidence
import com.qareeb.app.core.DistanceEstimate
import com.qareeb.app.core.FrequencyBand
import com.qareeb.app.core.LinkQuality
import com.qareeb.app.core.NetworkSnapshot
import com.qareeb.app.core.RttProbe
import com.qareeb.app.core.RttReason
import com.qareeb.app.core.RttResult
import com.qareeb.app.core.SignalBand
import com.qareeb.app.core.SignalStats
import com.qareeb.app.core.WifiMonitor
import com.qareeb.app.core.estimateDistance
import com.qareeb.app.core.linkQuality
import kotlinx.coroutines.launch
import java.util.Locale

private val NearGreen = Color(0xFF34C759)
private val MediumAmber = Color(0xFFFFC24B)
private val FarRed = Color(0xFFFF5D5D)
private val UnknownGrey = Color(0xFF9E9E9E)

/**
 * The network screen: what the phone is on, how close the router is, and how good the link to the
 * other phone is.
 *
 * Two rules run through it. A value Android will not hand over is shown as unavailable with the
 * reason, never invented. And a distance in metres is shown only when it was measured: the
 * signal-based estimate is a range with a confidence, and the distance between two phones is not
 * shown at all, because no phone can measure it.
 */
@Composable
fun WifiInfoScreen(peers: List<DeviceRow>, onBack: () -> Unit, onOpenProbe: () -> Unit) {
    val context = LocalContext.current
    val monitor = remember { WifiMonitor(context) }
    val snapshot by monitor.snapshot.collectAsState()
    val stats by monitor.stats.collectAsState()
    val scope = rememberCoroutineScope()

    val probe = remember { RttProbe(context) }
    var ranging by remember { mutableStateOf(false) }
    var rangingResult by remember { mutableStateOf<RttResult?>(null) }

    val prefs = remember {
        context.getSharedPreferences("qareeb_wifi", Context.MODE_PRIVATE)
    }
    var reference by remember {
        mutableStateOf(prefs.getInt(KEY_REFERENCE, Int.MIN_VALUE).takeIf { it < 0 })
    }
    var calibrationNote by remember { mutableStateOf(0) }

    // Set when the tap that triggered the permission dialog was the measurement button, so the
    // measurement runs the moment the grant lands instead of making him tap twice.
    var pendingRanging by remember { mutableStateOf(false) }

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { result ->
        monitor.refresh()
        if (pendingRanging) {
            pendingRanging = false
            if (result[android.Manifest.permission.ACCESS_FINE_LOCATION] == true) {
                ranging = true
                scope.launch {
                    // Read again after the grant: the access point address only becomes visible now.
                    rangingResult = probe.measure(monitor.read().bssid)
                    ranging = false
                }
            } else {
                rangingResult = RttResult(null, RttReason.NoPermission)
            }
        }
    }

    // The work starts when the screen appears and stops the moment it goes away: no timer, no
    // callback and no radio use behind a screen nobody is looking at.
    LaunchedEffect(Unit) { monitor.start(scope) }
    DisposableEffect(Unit) { onDispose { monitor.stop() } }

    val estimate = remember(snapshot.rssi, snapshot.frequencyMhz, reference) {
        estimateDistance(snapshot.rssi, snapshot.band, reference)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp)
    ) {
        Spacer(modifier = Modifier.height(14.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(
                    imageVector = Icons.AutoMirrored.Rounded.ArrowBack,
                    contentDescription = stringResource(R.string.settings_back),
                    tint = Ink
                )
            }
            Text(
                text = stringResource(R.string.wifi_info_title),
                fontSize = 22.sp,
                fontWeight = FontWeight.Bold,
                color = Ink,
                modifier = Modifier.weight(1f)
            )
            IconButton(onClick = { monitor.refresh() }) {
                Icon(
                    imageVector = Icons.Rounded.Refresh,
                    contentDescription = stringResource(R.string.wifi_info_refresh),
                    tint = MaterialTheme.colorScheme.primary
                )
            }
        }

        Spacer(modifier = Modifier.height(6.dp))

        // The network itself.
        GlassCard(modifier = Modifier.fillMaxWidth()) {
            Text(
                text = stringResource(R.string.wifi_info_ssid),
                style = MaterialTheme.typography.labelMedium,
                color = Ink.copy(alpha = 0.6f)
            )
            Spacer(modifier = Modifier.height(4.dp))
            Text(
                text = snapshot.ssid ?: if (snapshot.connected) {
                    stringResource(R.string.wifi_info_name_hidden)
                } else {
                    stringResource(R.string.wifi_info_disconnected)
                },
                fontSize = 26.sp,
                fontWeight = FontWeight.Bold,
                color = Ink,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis
            )
            // The name is the one field Android keeps behind location, and it does so on every
            // version: it stays redacted until the app holds fine location and the phone's location
            // switch is on, and no other permission unlocks it. So the ask lives here, beside the
            // name, and only if he taps it. Opening this screen asks for nothing.
            if (snapshot.ssid == null && snapshot.connected) {
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = stringResource(R.string.wifi_info_name_why),
                    style = MaterialTheme.typography.labelSmall,
                    color = Ink.copy(alpha = 0.6f)
                )
                Spacer(modifier = Modifier.height(8.dp))
                OutlinedButton(
                    onClick = {
                        if (!snapshot.permissionGranted) {
                            permissionLauncher.launch(
                                (PERM_LOCATION + listOfNotNull(PERM_WIFI_NEARBY)).toTypedArray()
                            )
                        } else {
                            runCatching {
                                context.startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
                            }
                        }
                    },
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Text(
                        text = stringResource(
                            if (!snapshot.permissionGranted) {
                                R.string.wifi_info_name_allow
                            } else {
                                R.string.wifi_info_name_open_location
                            }
                        ),
                        fontSize = 13.sp
                    )
                }
            }
            Spacer(modifier = Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusDot(online = snapshot.connected)
                Spacer(modifier = Modifier.size(6.dp))
                Text(
                    text = if (snapshot.connected) {
                        stringResource(R.string.wifi_info_connected)
                    } else {
                        stringResource(R.string.wifi_info_disconnected)
                    },
                    style = MaterialTheme.typography.labelMedium,
                    color = Ink.copy(alpha = 0.7f)
                )
                Spacer(modifier = Modifier.weight(1f))
                Text(
                    text = bandLabel(snapshot.band),
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.primary
                )
            }
        }

        Spacer(modifier = Modifier.height(18.dp))
        SectionTitle(stringResource(R.string.router_section))

        GlassCard(modifier = Modifier.fillMaxWidth()) {
            ProximityRing(
                percent = if (snapshot.connected) snapshot.percent else 0f,
                colour = colourOf(snapshot.signal),
                top = snapshot.rssi?.let { "$it ${stringResource(R.string.wifi_info_dbm)}" }
                    ?: stringResource(R.string.wifi_info_unavailable),
                bottom = if (snapshot.connected) {
                    "${(snapshot.percent * 100).toInt()}٪"
                } else {
                    stringResource(R.string.wifi_info_disconnected)
                }
            )
            Spacer(modifier = Modifier.height(10.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceEvenly
            ) {
                StatPill(stringResource(R.string.session_min), stats.minimum)
                StatPill(stringResource(R.string.session_avg), stats.average)
                StatPill(stringResource(R.string.session_max), stats.maximum)
            }
            Spacer(modifier = Modifier.height(12.dp))
            Text(
                text = stringResource(R.string.distance_title),
                style = MaterialTheme.typography.labelMedium,
                color = Ink.copy(alpha = 0.6f)
            )
            Spacer(modifier = Modifier.height(4.dp))
            Text(
                text = estimate?.let { distanceText(it) } ?: stringResource(R.string.wifi_info_unavailable),
                fontSize = 20.sp,
                fontWeight = FontWeight.SemiBold,
                color = Ink
            )
            if (estimate != null) {
                Spacer(modifier = Modifier.height(2.dp))
                Text(
                    text = confidenceText(estimate.confidence, estimate.calibrated),
                    style = MaterialTheme.typography.labelSmall,
                    color = Ink.copy(alpha = 0.6f)
                )
            }
            Spacer(modifier = Modifier.height(12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedButton(
                    onClick = {
                        val rssi = snapshot.rssi
                        if (rssi != null) {
                            reference = rssi
                            prefs.edit().putInt(KEY_REFERENCE, rssi).apply()
                            calibrationNote = R.string.calibrate_done
                        } else {
                            calibrationNote = R.string.calibrate_need_signal
                        }
                    },
                    modifier = Modifier.weight(1f)
                ) {
                    Text(stringResource(R.string.calibrate_action), fontSize = 13.sp)
                }
                if (reference != null) {
                    OutlinedButton(
                        onClick = {
                            reference = null
                            prefs.edit().remove(KEY_REFERENCE).apply()
                            calibrationNote = 0
                        }
                    ) {
                        Text(stringResource(R.string.calibrate_clear), fontSize = 13.sp)
                    }
                }
            }
            if (calibrationNote != 0) {
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = stringResource(calibrationNote),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary
                )
            } else if (reference == null) {
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = stringResource(R.string.calibrate_hint),
                    style = MaterialTheme.typography.labelSmall,
                    color = Ink.copy(alpha = 0.55f)
                )
            }

            Spacer(modifier = Modifier.height(14.dp))
            Button(
                onClick = {
                    if (ranging) return@Button
                    // A real measurement is the one place the platform demands location, so it is
                    // the one place the app asks for it, and only after a tap.
                    if (!snapshot.permissionGranted) {
                        pendingRanging = true
                        permissionLauncher.launch(
                            (PERM_LOCATION + listOfNotNull(PERM_WIFI_NEARBY)).toTypedArray()
                        )
                        return@Button
                    }
                    ranging = true
                    scope.launch {
                        rangingResult = probe.measure(snapshot.bssid)
                        ranging = false
                    }
                },
                enabled = !ranging,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(
                    if (ranging) {
                        stringResource(R.string.rtt_running)
                    } else {
                        stringResource(R.string.rtt_action)
                    }
                )
            }
            val rtt = rangingResult
            if (rtt != null) {
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = rttText(rtt),
                    style = MaterialTheme.typography.labelSmall,
                    color = if (rtt.meters != null) NearGreen else Ink.copy(alpha = 0.6f)
                )
            }
        }

        Spacer(modifier = Modifier.height(18.dp))
        SectionTitle(stringResource(R.string.device_section))

        GlassCard(modifier = Modifier.fillMaxWidth()) {
            if (peers.isEmpty()) {
                Text(
                    text = stringResource(R.string.device_empty),
                    style = MaterialTheme.typography.bodyMedium,
                    color = Ink.copy(alpha = 0.7f)
                )
            } else {
                peers.take(MAX_PEERS).forEachIndexed { index, row ->
                    if (index > 0) Spacer(modifier = Modifier.height(12.dp))
                    PeerRow(row)
                }
            }
            Spacer(modifier = Modifier.height(12.dp))
            Text(
                text = stringResource(R.string.device_note),
                style = MaterialTheme.typography.labelSmall,
                color = Ink.copy(alpha = 0.55f)
            )
        }

        Spacer(modifier = Modifier.height(18.dp))
        SectionTitle(stringResource(R.string.details_title))

        GlassCard(modifier = Modifier.fillMaxWidth()) {
            DetailRow(stringResource(R.string.wifi_info_ip), snapshot.ipv4, monospace = true)
            DetailRow(stringResource(R.string.wifi_info_ipv6), snapshot.ipv6.firstOrNull(), monospace = true)
            DetailRow(stringResource(R.string.wifi_info_gateway), snapshot.gateway, monospace = true)
            DetailRow(
                stringResource(R.string.wifi_info_dns),
                snapshot.dns.takeIf { it.isNotEmpty() }?.joinToString(" · "),
                monospace = true
            )
            DetailRow(stringResource(R.string.wifi_info_subnet), snapshot.subnet, monospace = true)
            DetailRow(stringResource(R.string.wifi_info_bssid), snapshot.bssid, monospace = true)
        }

        Spacer(modifier = Modifier.height(12.dp))
        Text(
            text = stringResource(R.string.wifi_info_note),
            style = MaterialTheme.typography.labelSmall,
            color = Ink.copy(alpha = 0.55f)
        )

        // The way to settle it with a reading instead of an argument.
        TextButton(onClick = onOpenProbe) {
            Text(stringResource(R.string.probe_open), fontSize = 13.sp)
        }
        Spacer(modifier = Modifier.height(40.dp))
    }
}

private const val KEY_REFERENCE = "reference_rssi"
private const val MAX_PEERS = 6

@Composable
private fun SectionTitle(text: String) {
    Text(
        text = text,
        fontSize = 17.sp,
        fontWeight = FontWeight.SemiBold,
        color = Ink,
        modifier = Modifier.padding(bottom = 8.dp)
    )
}

private fun colourOf(band: SignalBand): Color = when (band) {
    SignalBand.Strong -> NearGreen
    SignalBand.Medium -> MediumAmber
    SignalBand.Weak -> FarRed
    SignalBand.Unknown -> UnknownGrey
}

@Composable
private fun bandLabel(band: FrequencyBand): String = stringResource(
    when (band) {
        FrequencyBand.Ghz24 -> R.string.band_24
        FrequencyBand.Ghz5 -> R.string.band_5
        FrequencyBand.Ghz6 -> R.string.band_6
        FrequencyBand.Unknown -> R.string.band_unknown
    }
)

@Composable
private fun distanceText(estimate: DistanceEstimate): String {
    val low = String.format(Locale.US, "%.1f", estimate.lowMeters)
    val high = String.format(Locale.US, "%.1f", estimate.highMeters)
    return stringResource(R.string.distance_range, low, high)
}

@Composable
private fun confidenceText(confidence: Confidence, calibrated: Boolean): String {
    val label = stringResource(
        when (confidence) {
            Confidence.High -> R.string.confidence_high
            Confidence.Medium -> R.string.confidence_medium
            Confidence.Low -> R.string.confidence_low
            Confidence.None -> R.string.confidence_none
        }
    )
    return if (calibrated) {
        label
    } else {
        label + " · " + stringResource(R.string.distance_uncalibrated)
    }
}

@Composable
private fun rttText(result: RttResult): String {
    val meters = result.meters
    if (meters != null) {
        return stringResource(R.string.rtt_result, String.format(Locale.US, "%.1f", meters))
    }
    return stringResource(
        when (result.reason) {
            RttReason.NoManager -> R.string.rtt_no_manager
            RttReason.Unavailable -> R.string.rtt_unavailable
            RttReason.NoPermission -> R.string.rtt_no_permission
            RttReason.NoAccessPoint -> R.string.rtt_no_ap
            else -> R.string.rtt_failed
        }
    )
}

@Composable
private fun ProximityRing(percent: Float, colour: Color, top: String, bottom: String) {
    // Read once, in composition: a draw lambda may not ask the theme for anything.
    val ink = Ink
    val progress by animateFloatAsState(
        targetValue = percent.coerceIn(0f, 1f),
        animationSpec = tween(durationMillis = 700),
        label = "signal"
    )
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 4.dp),
        contentAlignment = Alignment.Center
    ) {
        Canvas(modifier = Modifier.size(200.dp)) {
            val stroke = 15.dp.toPx()
            val arcSize = Size(size.width - stroke, size.height - stroke)
            val topLeft = Offset(stroke / 2f, stroke / 2f)
            drawArc(
                color = ink.copy(alpha = 0.08f),
                startAngle = 135f,
                sweepAngle = 270f,
                useCenter = false,
                topLeft = topLeft,
                size = arcSize,
                style = Stroke(width = stroke, cap = StrokeCap.Round)
            )
            if (progress > 0.001f) {
                drawArc(
                    color = colour,
                    startAngle = 135f,
                    sweepAngle = 270f * progress,
                    useCenter = false,
                    topLeft = topLeft,
                    size = arcSize,
                    style = Stroke(width = stroke, cap = StrokeCap.Round)
                )
            }
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(
                text = top,
                fontSize = 24.sp,
                fontWeight = FontWeight.Bold,
                color = Ink
            )
            Text(
                text = bottom,
                style = MaterialTheme.typography.labelMedium,
                color = colour
            )
        }
    }
}

@Composable
private fun StatPill(label: String, value: Int?) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Text(
            text = value?.toString() ?: "—",
            fontSize = 16.sp,
            fontWeight = FontWeight.SemiBold,
            color = Ink
        )
        Text(
            text = label,
            style = MaterialTheme.typography.labelSmall,
            color = Ink.copy(alpha = 0.55f)
        )
    }
}

@Composable
private fun PeerRow(row: DeviceRow) {
    val quality = linkQuality(row.rttMs)
    val colour = when (quality) {
        LinkQuality.Strong -> NearGreen
        LinkQuality.Medium -> MediumAmber
        LinkQuality.Weak -> FarRed
        LinkQuality.Unknown -> UnknownGrey
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(
            modifier = Modifier
                .size(10.dp)
                .clip(CircleShape)
                .background(colour)
        )
        Spacer(modifier = Modifier.width(10.dp))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = row.peer.name.ifBlank { row.peer.deviceId },
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.SemiBold,
                color = Ink
            )
            val state = stringResource(
                when {
                    row.connected -> R.string.device_state_connected
                    row.online -> R.string.device_state_online
                    else -> R.string.device_state_offline
                }
            )
            Text(
                text = if (row.peer.host.isBlank()) state else state + " · " + row.peer.host,
                style = MaterialTheme.typography.labelSmall,
                color = Ink.copy(alpha = 0.6f)
            )
        }
        Column(horizontalAlignment = Alignment.End) {
            Text(
                text = row.rttMs?.let { stringResource(R.string.device_latency, it.toString()) }
                    ?: stringResource(R.string.device_latency_none),
                style = MaterialTheme.typography.labelSmall,
                color = Ink.copy(alpha = 0.75f)
            )
            Text(
                text = stringResource(
                    when (quality) {
                        LinkQuality.Strong -> R.string.quality_strong
                        LinkQuality.Medium -> R.string.quality_medium
                        LinkQuality.Weak -> R.string.quality_weak
                        LinkQuality.Unknown -> R.string.quality_unknown
                    }
                ),
                style = MaterialTheme.typography.labelSmall,
                color = colour
            )
        }
    }
}

@Composable
private fun DetailRow(label: String, value: String?, monospace: Boolean = false) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium,
            color = Ink.copy(alpha = 0.6f),
            modifier = Modifier.width(110.dp)
        )
        Text(
            text = value ?: stringResource(R.string.wifi_info_unavailable),
            fontSize = 13.sp,
            color = Ink,
            fontFamily = if (monospace) FontFamily.Monospace else FontFamily.Default,
            textAlign = TextAlign.End,
            maxLines = 3,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f)
        )
    }
}

