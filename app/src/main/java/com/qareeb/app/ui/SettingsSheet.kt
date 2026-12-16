package com.qareeb.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.qareeb.app.R
import com.qareeb.app.data.Accent
import com.qareeb.app.data.AppSettings
import com.qareeb.app.data.ThemeMode

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsSheet(
    settings: AppSettings,
    onChange: (AppSettings) -> Unit,
    onDismiss: () -> Unit
) {
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState()
    ) {
        Column(modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp)) {
            Text(
                text = stringResource(R.string.settings_title),
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold
            )

            Spacer(modifier = Modifier.height(18.dp))
            Text(
                text = stringResource(R.string.settings_theme),
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
            Spacer(modifier = Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ThemeChip(
                    label = stringResource(R.string.theme_system),
                    selected = settings.mode == ThemeMode.System
                ) { onChange(settings.copy(mode = ThemeMode.System)) }
                ThemeChip(
                    label = stringResource(R.string.theme_light),
                    selected = settings.mode == ThemeMode.Light
                ) { onChange(settings.copy(mode = ThemeMode.Light)) }
            }
            Spacer(modifier = Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ThemeChip(
                    label = stringResource(R.string.theme_dark),
                    selected = settings.mode == ThemeMode.Dark
                ) { onChange(settings.copy(mode = ThemeMode.Dark)) }
                ThemeChip(
                    label = stringResource(R.string.theme_space),
                    selected = settings.mode == ThemeMode.Space
                ) { onChange(settings.copy(mode = ThemeMode.Space)) }
            }

            Spacer(modifier = Modifier.height(22.dp))
            Text(
                text = stringResource(R.string.settings_accent),
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
            Spacer(modifier = Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                AccentDot(
                    accent = Accent.Teal,
                    label = stringResource(R.string.accent_teal),
                    selected = settings.accent == Accent.Teal
                ) { onChange(settings.copy(accent = Accent.Teal)) }
                AccentDot(
                    accent = Accent.Blue,
                    label = stringResource(R.string.accent_blue),
                    selected = settings.accent == Accent.Blue
                ) { onChange(settings.copy(accent = Accent.Blue)) }
                AccentDot(
                    accent = Accent.Purple,
                    label = stringResource(R.string.accent_purple),
                    selected = settings.accent == Accent.Purple
                ) { onChange(settings.copy(accent = Accent.Purple)) }
                AccentDot(
                    accent = Accent.Amber,
                    label = stringResource(R.string.accent_amber),
                    selected = settings.accent == Accent.Amber
                ) { onChange(settings.copy(accent = Accent.Amber)) }
                AccentDot(
                    accent = Accent.Rose,
                    label = stringResource(R.string.accent_rose),
                    selected = settings.accent == Accent.Rose
                ) { onChange(settings.copy(accent = Accent.Rose)) }
            }

            Spacer(modifier = Modifier.height(32.dp))
        }
    }
}

@Composable
private fun ThemeChip(label: String, selected: Boolean, onClick: () -> Unit) {
    FilterChip(
        selected = selected,
        onClick = onClick,
        label = { Text(label) }
    )
}

@Composable
private fun AccentDot(
    accent: Accent,
    label: String,
    selected: Boolean,
    onClick: () -> Unit
) {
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
