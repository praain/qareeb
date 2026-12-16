package com.qareeb.app.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTransformGestures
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
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Face
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import com.qareeb.app.R
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.math.max

private val BUILT_IN_AVATARS = listOf(
    R.drawable.avatar_1, R.drawable.avatar_2, R.drawable.avatar_3,
    R.drawable.avatar_4, R.drawable.avatar_5, R.drawable.avatar_6,
    R.drawable.avatar_7, R.drawable.avatar_8, R.drawable.avatar_9,
    R.drawable.avatar_10, R.drawable.avatar_11, R.drawable.avatar_12
)

@OptIn(ExperimentalFoundationApi::class, ExperimentalMaterial3Api::class)
@Composable
fun OnboardingScreen(onDone: (String, Uri?, Bitmap?) -> Unit) {
    val context = LocalContext.current
    var name by remember { mutableStateOf("") }
    var photo by remember { mutableStateOf<Uri?>(null) }
    var cropped by remember { mutableStateOf<Bitmap?>(null) }
    var chosenAvatar by remember { mutableStateOf<Int?>(null) }
    var editing by remember { mutableStateOf<Uri?>(null) }
    var showSheet by remember { mutableStateOf(false) }
    var showAvatars by remember { mutableStateOf(false) }
    var cameraTarget by remember { mutableStateOf<Uri?>(null) }
    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    val nameRequester = remember { BringIntoViewRequester() }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { picked ->
        if (picked != null) editing = picked
    }

    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        val target = cameraTarget
        if (taken && target != null) editing = target
    }

    fun takePhoto() {
        try {
            val dir = File(context.cacheDir, "captures").apply { mkdirs() }
            val file = File(dir, "photo-${System.currentTimeMillis()}.jpg")
            val uri = FileProvider.getUriForFile(context, context.packageName + ".fileprovider", file)
            cameraTarget = uri
            camera.launch(uri)
        } catch (e: Exception) {
            // No camera app on this phone: leave the sheet closed.
        }
    }

    val editingUri = editing
    if (editingUri != null) {
        PhotoCropScreen(
            uri = editingUri,
            onCancel = { editing = null },
            onDone = { result ->
                cropped = result
                chosenAvatar = null
                photo = editingUri
                editing = null
            }
        )
        return
    }

    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 28.dp, vertical = 24.dp)
        ) {
            Column(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .verticalScroll(scroll),
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                Spacer(modifier = Modifier.height(34.dp))
                QareebWordmark()
                Spacer(modifier = Modifier.height(12.dp))
                Text(
                    text = stringResource(R.string.onboarding_subtitle),
                    textAlign = TextAlign.Center,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )

                Spacer(modifier = Modifier.height(26.dp))
                PhotoPickerCircle(
                    photo = photo,
                    cropped = cropped,
                    avatarRes = chosenAvatar,
                    onClick = { showSheet = true }
                )
                TextButton(onClick = { showSheet = true }) {
                    Text(
                        if (photo == null && cropped == null) {
                            stringResource(R.string.onboarding_photo_add)
                        } else {
                            stringResource(R.string.onboarding_photo_change)
                        }
                    )
                }

                Spacer(modifier = Modifier.height(6.dp))
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text(stringResource(R.string.onboarding_name_label)) },
                    placeholder = { Text(stringResource(R.string.onboarding_name_hint)) },
                    singleLine = true,
                    modifier = Modifier
                        .fillMaxWidth()
                        .bringIntoViewRequester(nameRequester)
                        .onFocusChanged { focus ->
                            if (focus.isFocused) {
                                scope.launch { nameRequester.bringIntoView() }
                            }
                        }
                )
                Spacer(modifier = Modifier.height(16.dp))
            }

            Button(
                onClick = { onDone(name, photo, cropped) },
                enabled = name.isNotBlank(),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp)
            ) {
                Text(stringResource(R.string.onboarding_continue), fontSize = 16.sp)
            }
        }
    }

    if (showSheet) {
        val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(
            onDismissRequest = { showSheet = false },
            sheetState = sheetState,
            containerColor = MaterialTheme.colorScheme.surface
        ) {
            Column(modifier = Modifier.padding(horizontal = 20.dp).padding(bottom = 28.dp)) {
                Text(
                    text = stringResource(R.string.photo_sheet_title),
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold
                )
                Spacer(modifier = Modifier.height(12.dp))
                SheetOption(
                    icon = Icons.Rounded.PhotoLibrary,
                    label = stringResource(R.string.photo_from_gallery),
                    onClick = {
                        showSheet = false
                        picker.launch(
                            PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)
                        )
                    }
                )
                SheetOption(
                    icon = Icons.Rounded.PhotoCamera,
                    label = stringResource(R.string.photo_take),
                    onClick = {
                        showSheet = false
                        takePhoto()
                    }
                )
                SheetOption(
                    icon = Icons.Rounded.Face,
                    label = stringResource(R.string.photo_ready_made),
                    onClick = {
                        showSheet = false
                        showAvatars = true
                    }
                )
            }
        }
    }

    if (showAvatars) {
        val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(
            onDismissRequest = { showAvatars = false },
            sheetState = sheetState,
            containerColor = MaterialTheme.colorScheme.surface
        ) {
            Column(modifier = Modifier.padding(horizontal = 20.dp).padding(bottom = 28.dp)) {
                Text(
                    text = stringResource(R.string.photo_ready_made),
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold
                )
                Spacer(modifier = Modifier.height(14.dp))
                BUILT_IN_AVATARS.chunked(4).forEach { row ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        row.forEach { res ->
                            Box(
                                modifier = Modifier
                                    .weight(1f)
                                    .size(76.dp)
                                    .clip(CircleShape)
                                    .border(
                                        if (chosenAvatar == res) 2.dp else 1.dp,
                                        if (chosenAvatar == res) {
                                            MaterialTheme.colorScheme.primary
                                        } else {
                                            Color.White.copy(alpha = 0.12f)
                                        },
                                        CircleShape
                                    )
                                    .clickable {
                                        chosenAvatar = res
                                        cropped = decodeAvatar(context, res)
                                        photo = null
                                        showAvatars = false
                                    }
                            ) {
                                Image(
                                    painter = painterResource(res),
                                    contentDescription = null,
                                    modifier = Modifier.fillMaxSize()
                                )
                            }
                        }
                        repeat(4 - row.size) { Spacer(modifier = Modifier.weight(1f)) }
                    }
                    Spacer(modifier = Modifier.height(12.dp))
                }
            }
        }
    }
}

private fun decodeAvatar(context: Context, res: Int): Bitmap? = try {
    BitmapFactory.decodeResource(context.resources, res)
} catch (e: Exception) {
    null
}

/** The app name, set in a cool night-sky gradient rather than the accent green. */
@Composable
private fun QareebWordmark() {
    Text(
        text = stringResource(R.string.app_name),
        fontSize = 54.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = 2.sp,
        style = TextStyle(
            brush = Brush.linearGradient(
                listOf(Color(0xFFF2F6FF), Color(0xFF9FB9FF), Color(0xFFB99CFF))
            ),
            shadow = Shadow(color = Color(0x553FA9FF), blurRadius = 28f)
        )
    )
}

@Composable
private fun SheetOption(icon: ImageVector, label: String, onClick: () -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(18.dp))
            .background(Color.White.copy(alpha = 0.05f))
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 16.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Box(
            modifier = Modifier
                .size(42.dp)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.primary.copy(alpha = 0.16f)),
            contentAlignment = Alignment.Center
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(22.dp)
            )
        }
        Spacer(modifier = Modifier.width(14.dp))
        Text(text = label, style = MaterialTheme.typography.bodyLarge)
    }
    Spacer(modifier = Modifier.height(10.dp))
}

@Composable
private fun PhotoPickerCircle(photo: Uri?, cropped: Bitmap?, avatarRes: Int?, onClick: () -> Unit) {
    Box(
        modifier = Modifier
            .size(96.dp)
            .clip(CircleShape)
            .background(MaterialTheme.colorScheme.primary.copy(alpha = 0.16f))
            .border(1.dp, MaterialTheme.colorScheme.primary.copy(alpha = 0.55f), CircleShape)
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center
    ) {
        val result = cropped
        when {
            result != null -> Image(
                bitmap = result.asImageBitmap(),
                contentDescription = null,
                modifier = Modifier.fillMaxSize()
            )

            photo != null -> Avatar(path = null, uri = photo, size = 96, modifier = Modifier.fillMaxSize()) {}

            avatarRes != null -> Image(
                painter = painterResource(avatarRes),
                contentDescription = null,
                modifier = Modifier.fillMaxSize()
            )

            else -> Icon(
                imageVector = Icons.Rounded.Person,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(46.dp)
            )
        }
    }
}

/**
 * Crop and zoom the picked photo inside a square, then hand back a 512px square bitmap.
 *
 * The picture is drawn at its full covered size and the frame clips it, so moving or zooming can
 * never uncover an empty edge: the frame always stays inside the image.
 */
@Composable
private fun PhotoCropScreen(uri: Uri, onCancel: () -> Unit, onDone: (Bitmap) -> Unit) {
    val context = LocalContext.current
    val density = LocalDensity.current
    val source by produceState<Bitmap?>(initialValue = null, key1 = uri) {
        value = withContext(Dispatchers.IO) { loadScaledBitmap(context, uri, 1600) }
    }

    var zoom by remember { mutableStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    var box by remember { mutableStateOf(IntSize.Zero) }

    Surface(modifier = Modifier.fillMaxSize(), color = Color.Black) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 20.dp, vertical = 20.dp)
        ) {
            Text(
                text = stringResource(R.string.onboarding_crop_title),
                fontSize = 20.sp,
                fontWeight = FontWeight.SemiBold,
                color = Color.White
            )

            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .onSizeChanged { box = it },
                contentAlignment = Alignment.Center
            ) {
                val bitmap = source
                if (bitmap == null) {
                    Text(
                        text = stringResource(R.string.onboarding_crop_loading),
                        style = MaterialTheme.typography.bodySmall,
                        color = Color.White.copy(alpha = 0.6f)
                    )
                } else if (box.width > 0 && box.height > 0) {
                    val side = minOf(box.width, box.height).toFloat()
                    val cover = max(side / bitmap.width, side / bitmap.height)
                    Box(
                        modifier = Modifier
                            .size(with(density) { side.toDp() })
                            .clip(RoundedCornerShape(22.dp))
                            .background(Color.Black)
                            .border(
                                1.dp,
                                MaterialTheme.colorScheme.primary.copy(alpha = 0.5f),
                                RoundedCornerShape(22.dp)
                            )
                            .pointerInput(bitmap, side) {
                                detectTransformGestures { _, pan, gestureZoom, _ ->
                                    val next = (zoom * gestureZoom).coerceIn(1f, 6f)
                                    val maxX = ((bitmap.width * cover * next) - side) / 2f
                                    val maxY = ((bitmap.height * cover * next) - side) / 2f
                                    zoom = next
                                    offset = Offset(
                                        (offset.x + pan.x).coerceIn(-maxX, maxX),
                                        (offset.y + pan.y).coerceIn(-maxY, maxY)
                                    )
                                }
                            },
                        contentAlignment = Alignment.Center
                    ) {
                        Image(
                            bitmap = bitmap.asImageBitmap(),
                            contentDescription = null,
                            modifier = Modifier
                                .size(
                                    width = with(density) { (bitmap.width * cover).toDp() },
                                    height = with(density) { (bitmap.height * cover).toDp() }
                                )
                                .graphicsLayer(
                                    scaleX = zoom,
                                    scaleY = zoom,
                                    translationX = offset.x,
                                    translationY = offset.y
                                )
                        )
                    }
                }
            }

            Spacer(modifier = Modifier.height(16.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                OutlinedButton(
                    onClick = onCancel,
                    modifier = Modifier.weight(1f).height(50.dp)
                ) {
                    Text(stringResource(R.string.cancel))
                }
                Button(
                    onClick = {
                        val bitmap = source ?: return@Button
                        val side = minOf(box.width, box.height).toFloat()
                        if (side <= 0f) return@Button
                        val cover = max(side / bitmap.width, side / bitmap.height)
                        val scale = cover * zoom
                        val cropSize = (side / scale).coerceAtMost(
                            minOf(bitmap.width, bitmap.height).toFloat()
                        ).coerceAtLeast(1f)
                        val left = (bitmap.width / 2f - cropSize / 2f - offset.x / scale)
                            .coerceIn(0f, (bitmap.width - cropSize).coerceAtLeast(0f))
                        val top = (bitmap.height / 2f - cropSize / 2f - offset.y / scale)
                            .coerceIn(0f, (bitmap.height - cropSize).coerceAtLeast(0f))
                        val sizePx = cropSize.toInt().coerceAtLeast(1)
                        val square = Bitmap.createBitmap(bitmap, left.toInt(), top.toInt(), sizePx, sizePx)
                        onDone(Bitmap.createScaledBitmap(square, 512, 512, true))
                    },
                    modifier = Modifier.weight(1f).height(50.dp)
                ) {
                    Text(stringResource(R.string.onboarding_crop_done))
                }
            }
        }
    }
}

private fun loadScaledBitmap(context: Context, uri: Uri, maxSide: Int): Bitmap? = try {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
    var sample = 1
    while (bounds.outWidth / sample > maxSide || bounds.outHeight / sample > maxSide) {
        sample *= 2
    }
    val options = BitmapFactory.Options().apply { inSampleSize = sample }
    context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) }
} catch (e: Exception) {
    null
}
