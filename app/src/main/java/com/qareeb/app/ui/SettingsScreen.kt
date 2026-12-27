package com.qareeb.app.ui

import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.FileProvider
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.qareeb.app.R
import com.qareeb.app.core.TrustedDevice
import com.qareeb.app.data.Accent
import com.qareeb.app.data.DevicePhoto
import com.qareeb.app.data.AppSettings
import com.qareeb.app.data.Ringtone
import com.qareeb.app.notify.Ringer
import com.qareeb.app.data.ThemeMode
import com.qareeb.app.data.WinterScene
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

private const val REPO_URL = "https://github.com/praain/qareeb"

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    settings: AppSettings,
    notificationsAllowed: Boolean,
    onAskNotifications: () -> Unit,
    downloadFolder: String,
    ftpRunning: Boolean,
    ftpAddress: String,
    ftpUser: String,
    ftpPin: String,
    sharedFolderCount: Int,
    trustedDevices: List<TrustedDevice>,
    onChange: (AppSettings) -> Unit,
    onToggleFtp: (Boolean) -> Unit,
    onOpenSharedFolders: () -> Unit,
    onRevokeTrust: (String) -> Unit,
    onClearHistory: () -> Unit,
    onBack: () -> Unit
) {
    val context = LocalContext.current
    var confirmClear by remember { mutableStateOf(false) }
    val version = remember { appVersion(context) }

    // The device picture: pick one from the phone, crop it square, keep it for calls.
    var pickingPhoto by remember { mutableStateOf(false) }
    var croppingPhoto by remember { mutableStateOf<Bitmap?>(null) }
    var cameraTarget by remember { mutableStateOf<android.net.Uri?>(null) }
    var hasPhoto by remember { mutableStateOf(DevicePhoto.hasOwn(context)) }
    val photoScope = rememberCoroutineScope()
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        val target = cameraTarget
        if (taken && target != null) {
            photoScope.launch {
                val loaded = withContext(Dispatchers.IO) { DevicePhoto.loadFrom(context, target) }
                if (loaded != null) croppingPhoto = loaded
            }
        }
    }

    if (pickingPhoto) {
        PhotoGridScreen(
            onPick = { uri ->
                pickingPhoto = false
                photoScope.launch {
                    val loaded = withContext(Dispatchers.IO) { DevicePhoto.loadFrom(context, uri) }
                    if (loaded != null) croppingPhoto = loaded
                }
            },
            onCamera = {
                pickingPhoto = false
                runCatching {
                    val dir = File(context.cacheDir, "captures").apply { mkdirs() }
                    val file = File(dir, "device-${System.currentTimeMillis()}.jpg")
                    val uri = FileProvider.getUriForFile(
                        context,
                        context.packageName + ".fileprovider",
                        file
                    )
                    cameraTarget = uri
                    camera.launch(uri)
                }
            },
            onClose = { pickingPhoto = false }
        )
        return
    }

    val cropping = croppingPhoto
    if (cropping != null) {
        PhotoCropScreen(
            bitmap = cropping,
            onCancel = { croppingPhoto = null },
            onDone = { result ->
                DevicePhoto.saveOwn(context, result)
                hasPhoto = true
                croppingPhoto = null
            }
        )
        return
    }

    Scaffold(
        containerColor = Color.Transparent,
        topBar = {
            TopAppBar(
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Rounded.ArrowBack,
                            contentDescription = stringResource(R.string.back)
                        )
                    }
                },
                title = {
                    Text(
                        text = stringResource(R.string.settings_title),
                        style = MaterialTheme.typography.titleLarge,
                        fontWeight = FontWeight.SemiBold
                    )
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = Color.Transparent,
                    titleContentColor = Ink
                )
            )
        }
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 8.dp)
        ) {
            SettingsSection(stringResource(R.string.settings_appearance)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ThemeChip(stringResource(R.string.theme_system), settings.mode == ThemeMode.System) {
                        onChange(settings.copy(mode = ThemeMode.System))
                    }
                    ThemeChip(stringResource(R.string.theme_light), settings.mode == ThemeMode.Light) {
                        onChange(settings.copy(mode = ThemeMode.Light))
                    }
                }
                Spacer(modifier = Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ThemeChip(stringResource(R.string.theme_dark), settings.mode == ThemeMode.Dark) {
                        onChange(settings.copy(mode = ThemeMode.Dark))
                    }
                    ThemeChip(stringResource(R.string.theme_space), settings.mode == ThemeMode.Space) {
                        onChange(settings.copy(mode = ThemeMode.Space))
                    }
                }
                Spacer(modifier = Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ThemeChip(stringResource(R.string.theme_snow), settings.mode == ThemeMode.Snow) {
                        onChange(settings.copy(mode = ThemeMode.Snow))
                    }
                }
                // The two pictures belong to the snow theme, so the choice only shows up once that
                // theme is on. Picking one keeps the theme and swaps the photograph behind it.
                if (settings.mode == ThemeMode.Snow) {
                    Spacer(modifier = Modifier.height(14.dp))
                    Text(
                        text = stringResource(R.string.settings_snow_background),
                        style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Spacer(modifier = Modifier.height(10.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        ThemeChip(
                            stringResource(R.string.snow_background_forest),
                            settings.winterScene == WinterScene.Forest
                        ) {
                            onChange(settings.copy(winterScene = WinterScene.Forest))
                        }
                        ThemeChip(
                            stringResource(R.string.snow_background_sunset),
                            settings.winterScene == WinterScene.Sunset
                        ) {
                            onChange(settings.copy(winterScene = WinterScene.Sunset))
                        }
                    }
                }
                Spacer(modifier = Modifier.height(16.dp))
                Text(
                    text = stringResource(R.string.settings_accent),
                    style = MaterialTheme.typography.labelLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
                Spacer(modifier = Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    AccentDot(Accent.Teal, stringResource(R.string.accent_teal), settings.accent == Accent.Teal) {
                        onChange(settings.copy(accent = Accent.Teal))
                    }
                    AccentDot(Accent.Blue, stringResource(R.string.accent_blue), settings.accent == Accent.Blue) {
                        onChange(settings.copy(accent = Accent.Blue))
                    }
                    AccentDot(Accent.Purple, stringResource(R.string.accent_purple), settings.accent == Accent.Purple) {
                        onChange(settings.copy(accent = Accent.Purple))
                    }
                    AccentDot(Accent.Amber, stringResource(R.string.accent_amber), settings.accent == Accent.Amber) {
                        onChange(settings.copy(accent = Accent.Amber))
                    }
                    AccentDot(Accent.Rose, stringResource(R.string.accent_rose), settings.accent == Accent.Rose) {
                        onChange(settings.copy(accent = Accent.Rose))
                    }
                }
            }

            SettingsSection(stringResource(R.string.settings_notifications)) {
                SwitchRow(
                    title = stringResource(R.string.settings_notifications_enabled),
                    description = if (notificationsAllowed) {
                        null
                    } else {
                        stringResource(R.string.settings_notifications_need)
                    },
                    checked = settings.notificationsEnabled
                ) { enabled ->
                    // Switching them on is the moment the permission becomes relevant.
                    if (enabled && !notificationsAllowed) {
                        onAskNotifications()
                    } else {
                        onChange(settings.copy(notificationsEnabled = enabled))
                    }
                }
                SwitchRow(
                    title = stringResource(R.string.settings_sound),
                    description = null,
                    checked = settings.notificationSound,
                    enabled = settings.notificationsEnabled
                ) { onChange(settings.copy(notificationSound = it)) }
                SwitchRow(
                    title = stringResource(R.string.settings_vibration),
                    description = null,
                    checked = settings.notificationVibration,
                    enabled = settings.notificationsEnabled
                ) { onChange(settings.copy(notificationVibration = it)) }
            }

            SettingsSection(stringResource(R.string.settings_ringtone)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ThemeChip(stringResource(R.string.ringtone_one), settings.ringtone == Ringtone.One) {
                        onChange(settings.copy(ringtone = Ringtone.One))
                    }
                    ThemeChip(stringResource(R.string.ringtone_two), settings.ringtone == Ringtone.Two) {
                        onChange(settings.copy(ringtone = Ringtone.Two))
                    }
                    ThemeChip(stringResource(R.string.ringtone_three), settings.ringtone == Ringtone.Three) {
                        onChange(settings.copy(ringtone = Ringtone.Three))
                    }
                }
                Spacer(modifier = Modifier.height(10.dp))
                TextButton(onClick = { Ringer.preview(context, settings.ringtone) }) {
                    Text(stringResource(R.string.ringtone_preview), fontSize = 13.sp)
                }
            }

            SettingsSection(stringResource(R.string.settings_device_photo)) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { pickingPhoto = true }
                        .padding(vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = stringResource(
                            if (hasPhoto) R.string.device_photo_change else R.string.device_photo_pick
                        ),
                        fontSize = 14.sp
                    )
                }
                Text(
                    text = stringResource(R.string.settings_device_photo_desc),
                    fontSize = 12.sp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }

            SettingsSection(stringResource(R.string.settings_chats)) {
                SwitchRow(
                    title = stringResource(R.string.settings_save_history),
                    description = stringResource(R.string.settings_save_history_desc),
                    checked = settings.saveHistory
                ) { onChange(settings.copy(saveHistory = it)) }
            }

            SettingsSection(stringResource(R.string.settings_files)) {
                SwitchRow(
                    title = stringResource(R.string.settings_auto_accept),
                    description = stringResource(R.string.settings_auto_accept_desc),
                    checked = settings.autoAcceptFiles
                ) { onChange(settings.copy(autoAcceptFiles = it)) }
                Spacer(modifier = Modifier.height(14.dp))
                Text(
                    text = stringResource(R.string.settings_max_size),
                    style = MaterialTheme.typography.bodyMedium
                )
                Spacer(modifier = Modifier.height(8.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    listOf(50, 100, 200, 500).forEach { size ->
                        FilterChip(
                            selected = settings.maxFileSizeMb == size,
                            onClick = { onChange(settings.copy(maxFileSizeMb = size)) },
                            // Equal widths and one line each: a long label used to wrap to one
                            // character per line and get clipped at the end of the row.
                            modifier = Modifier.weight(1f),
                            label = {
                                Text(
                                    text = "$size ${stringResource(R.string.mb)}",
                                    maxLines = 1,
                                    softWrap = false,
                                    textAlign = TextAlign.Center,
                                    style = MaterialTheme.typography.labelMedium,
                                    modifier = Modifier.fillMaxWidth()
                                )
                            }
                        )
                    }
                }
            }

            SettingsSection(stringResource(R.string.settings_ftp)) {
                SwitchRow(
                    title = stringResource(R.string.settings_ftp_enabled),
                    description = stringResource(R.string.settings_ftp_desc),
                    checked = settings.ftpEnabled
                ) { onToggleFtp(it) }
                if (settings.ftpEnabled) {
                    Spacer(modifier = Modifier.height(10.dp))
                    InfoRow(
                        stringResource(R.string.settings_ftp_address),
                        when {
                            ftpRunning -> ftpAddress
                            ftpAddress.isEmpty() -> stringResource(R.string.settings_ftp_no_network)
                            else -> stringResource(R.string.settings_ftp_stopped)
                        }
                    )
                    Spacer(modifier = Modifier.height(8.dp))
                    InfoRow(stringResource(R.string.settings_ftp_user), ftpUser)
                    Spacer(modifier = Modifier.height(8.dp))
                    InfoRow(stringResource(R.string.settings_ftp_pin), ftpPin)
                    Spacer(modifier = Modifier.height(8.dp))
                    TextButton(onClick = onOpenSharedFolders) {
                        Text(
                            text = stringResource(R.string.settings_ftp_folders) +
                                " (" + sharedFolderCount + ")",
                            color = MaterialTheme.colorScheme.primary
                        )
                    }
                    Spacer(modifier = Modifier.height(4.dp))
                    SwitchRow(
                        title = stringResource(R.string.settings_ftp_delete),
                        description = stringResource(R.string.settings_ftp_delete_desc),
                        checked = settings.ftpAllowDelete
                    ) { onChange(settings.copy(ftpAllowDelete = it)) }
                }
                Spacer(modifier = Modifier.height(12.dp))
                SwitchRow(
                    title = stringResource(R.string.settings_admin),
                    description = stringResource(R.string.settings_admin_desc),
                    checked = settings.adminMode
                ) { onChange(settings.copy(adminMode = it)) }
                if (settings.adminMode) {
                    Text(
                        text = stringResource(R.string.settings_admin_on),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.error
                    )
                }
            }

            SettingsSection(stringResource(R.string.settings_privacy)) {
                SwitchRow(
                    title = stringResource(R.string.settings_show_name),
                    description = stringResource(R.string.settings_show_name_desc),
                    checked = settings.showNameToDevices
                ) { onChange(settings.copy(showNameToDevices = it)) }
            }

            SettingsSection(stringResource(R.string.settings_trusted)) {
                if (trustedDevices.isEmpty()) {
                    Text(
                        text = stringResource(R.string.settings_trusted_empty),
                        style = MaterialTheme.typography.bodySmall,
                        color = Ink.copy(alpha = 0.6f)
                    )
                } else {
                    trustedDevices.forEach { device ->
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(vertical = 6.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = device.name,
                                    style = MaterialTheme.typography.bodyMedium,
                                    color = Ink
                                )
                                Text(
                                    text = device.fingerprint,
                                    style = MaterialTheme.typography.labelSmall,
                                    fontFamily = FontFamily.Monospace,
                                    color = Ink.copy(alpha = 0.5f)
                                )
                            }
                            TextButton(onClick = { onRevokeTrust(device.deviceId) }) {
                                Text(
                                    text = stringResource(R.string.settings_revoke),
                                    color = MaterialTheme.colorScheme.error
                                )
                            }
                        }
                    }
                }
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = stringResource(R.string.settings_trusted_hint),
                    style = MaterialTheme.typography.labelSmall,
                    color = Ink.copy(alpha = 0.45f)
                )
            }

            SettingsSection(stringResource(R.string.settings_storage)) {
                InfoRow(stringResource(R.string.settings_download_folder), downloadFolder)
                Spacer(modifier = Modifier.height(10.dp))
                TextButton(onClick = { confirmClear = true }) {
                    Text(
                        text = stringResource(R.string.settings_clear_history),
                        color = MaterialTheme.colorScheme.error
                    )
                }
            }

            SettingsSection(stringResource(R.string.settings_about)) {
                // What the app is, in the same three plain lines the first screen used to carry.
                // They belong here: read once, when someone goes looking, not on every launch.
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(
                        text = stringResource(R.string.intro_1),
                        style = MaterialTheme.typography.bodyMedium,
                        color = Ink.copy(alpha = 0.9f)
                    )
                    Text(
                        text = stringResource(R.string.intro_2),
                        style = MaterialTheme.typography.bodyMedium,
                        color = Ink.copy(alpha = 0.9f)
                    )
                    Text(
                        text = stringResource(R.string.intro_3),
                        style = MaterialTheme.typography.bodyMedium,
                        color = Ink.copy(alpha = 0.9f)
                    )
                }
                Spacer(modifier = Modifier.height(12.dp))
                InfoRow(stringResource(R.string.settings_developer), "Mr_PraAin")
                Spacer(modifier = Modifier.height(8.dp))
                // The version is read from the package so it cannot drift from the build.
                InfoRow(stringResource(R.string.settings_version), version)
                Spacer(modifier = Modifier.height(10.dp))
                TextButton(onClick = {
                    runCatching {
                        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(REPO_URL)))
                    }
                }) {
                    Text(stringResource(R.string.settings_repo))
                }
                // The Pexels licence does not ask for this. The photographer gave the picture for
                // free, so the app says whose it is.
                Text(
                    text = stringResource(R.string.settings_photo_credit),
                    style = MaterialTheme.typography.labelSmall,
                    color = Ink.copy(alpha = 0.5f),
                    modifier = Modifier.padding(start = 4.dp, top = 4.dp)
                )
                Text(
                    text = stringResource(R.string.settings_photo_credit_sunset),
                    style = MaterialTheme.typography.labelSmall,
                    color = Ink.copy(alpha = 0.5f),
                    modifier = Modifier.padding(start = 4.dp, top = 2.dp)
                )
            }

            Spacer(modifier = Modifier.height(24.dp))
        }
    }

    if (confirmClear) {
        AlertDialog(
            onDismissRequest = { confirmClear = false },
            title = { Text(stringResource(R.string.settings_clear_history)) },
            text = { Text(stringResource(R.string.settings_clear_confirm)) },
            confirmButton = {
                TextButton(onClick = {
                    onClearHistory()
                    confirmClear = false
                }) {
                    Text(stringResource(R.string.clear), color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = {
                TextButton(onClick = { confirmClear = false }) {
                    Text(stringResource(R.string.cancel))
                }
            }
        )
    }
}

@Composable
private fun SettingsSection(title: String, content: @Composable () -> Unit) {
    Column(modifier = Modifier.padding(bottom = 14.dp)) {
        Text(
            text = title,
            style = MaterialTheme.typography.labelLarge,
            color = MaterialTheme.colorScheme.primary,
            fontWeight = FontWeight.SemiBold,
            modifier = Modifier.padding(start = 4.dp, bottom = 6.dp)
        )
        Surface(
            color = Ink.copy(alpha = 0.06f),
            shape = RoundedCornerShape(20.dp),
            border = BorderStroke(1.dp, Ink.copy(alpha = 0.10f)),
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
                content()
            }
        }
    }
}

@Composable
private fun SwitchRow(
    title: String,
    description: String?,
    checked: Boolean,
    enabled: Boolean = true,
    onCheckedChange: (Boolean) -> Unit
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = title,
                style = MaterialTheme.typography.bodyLarge,
                color = if (enabled) {
                    MaterialTheme.colorScheme.onSurface
                } else {
                    MaterialTheme.colorScheme.onSurfaceVariant
                }
            )
            if (description != null) {
                Text(
                    text = description,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
        Switch(checked = checked, onCheckedChange = onCheckedChange, enabled = enabled)
    }
}

@Composable
private fun InfoRow(title: String, value: String) {
    Column {
        Text(
            text = title,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface
        )
    }
}

@Composable
private fun ThemeChip(label: String, selected: Boolean, onClick: () -> Unit) {
    FilterChip(selected = selected, onClick = onClick, label = { Text(label) })
}

@Composable
private fun AccentDot(accent: Accent, label: String, selected: Boolean, onClick: () -> Unit) {
    val color = schemeFor(accent, ThemeMode.Light).primary
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Box(
            modifier = Modifier
                .size(42.dp)
                .clip(CircleShape)
                .background(color)
                .border(
                    width = if (selected) 3.dp else 0.dp,
                    color = MaterialTheme.colorScheme.onSurface,
                    shape = CircleShape
                )
                .clickable(onClick = onClick),
            contentAlignment = Alignment.Center
        ) {
            if (selected) {
                Icon(
                    imageVector = Icons.Rounded.Check,
                    contentDescription = null,
                    tint = Color.White
                )
            }
        }
        Spacer(modifier = Modifier.height(6.dp))
        Text(
            text = label,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}
