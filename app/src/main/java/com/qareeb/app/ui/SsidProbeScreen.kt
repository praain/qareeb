package com.qareeb.app.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.qareeb.app.R
import com.qareeb.app.core.SsidProbe

/**
 * The diagnostic: ask for the nearby-devices permission only, then print exactly what the platform
 * returns about the connected network. It exists to settle a question with a reading from the phone
 * instead of an argument: if the name comes back, the name can be shown; if it comes back as
 * `<unknown ssid>`, the phone itself says the name is behind location.
 *
 * Nothing here is interpreted, and no value is filled in when the system withholds it.
 */
@Composable
fun SsidProbeScreen(onBack: () -> Unit) {
    val context = LocalContext.current
    var report by remember { mutableStateOf(SsidProbe.report(context)) }
    var copied by remember { mutableStateOf(false) }

    val launcher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) {
        // Whether he allows it or not, the reading is taken again and printed as it comes.
        report = SsidProbe.report(context)
        copied = false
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
                text = stringResource(R.string.probe_title),
                fontSize = 22.sp,
                fontWeight = FontWeight.Bold,
                color = Ink
            )
        }

        Spacer(modifier = Modifier.height(10.dp))
        Text(
            text = stringResource(R.string.probe_intro),
            style = MaterialTheme.typography.bodySmall,
            color = Ink.copy(alpha = 0.75f)
        )

        Spacer(modifier = Modifier.height(14.dp))
        Row {
            val permission = SsidProbe.PERMISSION
            Button(
                onClick = {
                    if (permission != null) launcher.launch(permission)
                    report = SsidProbe.report(context)
                },
                modifier = Modifier.weight(1f)
            ) {
                Text(
                    text = stringResource(
                        if (permission == null) R.string.probe_refresh else R.string.probe_run
                    ),
                    fontSize = 14.sp
                )
            }
        }

        Spacer(modifier = Modifier.height(8.dp))
        OutlinedButton(
            onClick = {
                val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                clipboard?.setPrimaryClip(ClipData.newPlainText("qareeb-ssid", report))
                copied = true
            },
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(
                text = stringResource(if (copied) R.string.probe_copied else R.string.probe_copy),
                fontSize = 14.sp
            )
        }

        Spacer(modifier = Modifier.height(14.dp))
        GlassCard(modifier = Modifier.fillMaxWidth()) {
            Text(
                text = report,
                style = MaterialTheme.typography.labelSmall,
                fontFamily = FontFamily.Monospace,
                color = Ink,
                lineHeight = 17.sp
            )
        }

        Spacer(modifier = Modifier.height(12.dp))
        Text(
            text = stringResource(R.string.probe_note),
            style = MaterialTheme.typography.labelSmall,
            color = Ink.copy(alpha = 0.55f)
        )
        Spacer(modifier = Modifier.height(40.dp))
    }
}
