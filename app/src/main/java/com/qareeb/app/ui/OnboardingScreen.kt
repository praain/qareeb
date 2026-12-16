package com.qareeb.app.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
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
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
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
import kotlin.math.min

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
    // The photo is decoded before the crop screen opens, so it is already there when the screen
    // appears instead of showing a loading line and waiting for a tap.
    var editing by remember { mutableStateOf<Bitmap?>(null) }
    var editingUri by remember { mutableStateOf<Uri?>(null) }
    var showSheet by remember { mutableStateOf(false) }
    var showAvatars by remember { mutableStateOf(false) }
    var cameraTarget by remember { mutableStateOf<Uri?>(null) }
    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    val nameRequester = remember { BringIntoViewRequester() }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { picked ->
        if (picked != null) {
            scope.launch {
                val loaded = withContext(Dispatchers.IO) { loadScaledBitmap(context, picked, 1600) }
                if (loaded != null) {
                    editingUri = picked
                    editing = loaded
                }
            }
        }
    }

    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        val target = cameraTarget
        if (taken && target != null) {
            scope.launch {
                val loaded = withContext(Dispatchers.IO) { loadScaledBitmap(context, target, 1600) }
                if (loaded != null) {
                    editingUri = target
                    editing = loaded
                }
            }
        }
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

    val cropping = editing
    if (cropping != null) {
        PhotoCropScreen(
            bitmap = cropping,
            onCancel = {
                editing = null
                editingUri = null
            },
            onDone = { result ->
                cropped = result
                chosenAvatar = null
                photo = editingUri
                editing = null
                editingUri = null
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
 * Crop and zoom the photo inside a square, the way a gallery does it.
 *
 * The photo covers the whole screen and the square sits on top of it, so the picture can never
 * leave a gap inside the box: the transform is clamped to keep the image over the screen, and the
 * box is always inside the screen. The box carries the rule-of-thirds grid and L brackets in the
 * app's accent colour, and everything outside it is dimmed.
 */
@Composable
private fun PhotoCropScreen(bitmap: Bitmap, onCancel: () -> Unit, onDone: (Bitmap) -> Unit) {
    val accent = MaterialTheme.colorScheme.primary
    var zoom by remember { mutableStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    var canvas by remember { mutableStateOf(IntSize.Zero) }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black)
            .onSizeChanged { canvas = it }
            .pointerInput(bitmap, canvas) {
                if (canvas.width == 0 || canvas.height == 0) return@pointerInput
                val width = canvas.width.toFloat()
                val height = canvas.height.toFloat()
                val base = max(width / bitmap.width, height / bitmap.height)
                detectTransformGestures { _, pan, gestureZoom, _ ->
                    val next = (zoom * gestureZoom).coerceIn(1f, 6f)
                    val scale = base * next
                    val maxX = ((bitmap.width * scale - width) / 2f).coerceAtLeast(0f)
                    val maxY = ((bitmap.height * scale - height) / 2f).coerceAtLeast(0f)
                    zoom = next
                    offset = Offset(
                        (offset.x + pan.x).coerceIn(-maxX, maxX),
                        (offset.y + pan.y).coerceIn(-maxY, maxY)
                    )
                }
            }
    ) {
        Image(
            bitmap = bitmap.asImageBitmap(),
            contentDescription = null,
            contentScale = ContentScale.Crop,
            modifier = Modifier
                .fillMaxSize()
                .graphicsLayer(
                    scaleX = zoom,
                    scaleY = zoom,
                    translationX = offset.x,
                    translationY = offset.y
                )
        )

        val width = canvas.width.toFloat()
        val height = canvas.height.toFloat()
        val boxSide = min(width, height) * 0.86f
        val boxLeft = (width - boxSide) / 2f
        val boxTop = (height - boxSide) / 2f

        if (boxSide > 0f) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val dim = Color.Black.copy(alpha = 0.55f)
                drawRect(dim, Offset(0f, 0f), Size(size.width, boxTop))
                drawRect(
                    dim,
                    Offset(0f, boxTop + boxSide),
                    Size(size.width, size.height - boxTop - boxSide)
                )
                drawRect(dim, Offset(0f, boxTop), Size(boxLeft, boxSide))
                drawRect(
                    dim,
                    Offset(boxLeft + boxSide, boxTop),
                    Size(size.width - boxLeft - boxSide, boxSide)
                )

                val line = accent.copy(alpha = 0.55f)
                val thin = 1.dp.toPx()
                for (i in 1..2) {
                    val x = boxLeft + boxSide * i / 3f
                    drawLine(line, Offset(x, boxTop), Offset(x, boxTop + boxSide), thin)
                    val y = boxTop + boxSide * i / 3f
                    drawLine(line, Offset(boxLeft, y), Offset(boxLeft + boxSide, y), thin)
                }

                val arm = boxSide * 0.16f
                val thick = 3.dp.toPx()
                listOf(
                    Triple(Offset(boxLeft, boxTop), 1f, 1f),
                    Triple(Offset(boxLeft + boxSide, boxTop), -1f, 1f),
                    Triple(Offset(boxLeft, boxTop + boxSide), 1f, -1f),
                    Triple(Offset(boxLeft + boxSide, boxTop + boxSide), -1f, -1f)
                ).forEach { (corner, stepX, stepY) ->
                    drawLine(
                        accent,
                        corner,
                        Offset(corner.x + arm * stepX, corner.y),
                        thick,
                        StrokeCap.Round
                    )
                    drawLine(
                        accent,
                        corner,
                        Offset(corner.x, corner.y + arm * stepY),
                        thick,
                        StrokeCap.Round
                    )
                }
            }
        }

        // The title and the buttons sit on the photo behind a light scrim, so the picture stays
        // edge to edge.
        Column(modifier = Modifier.fillMaxSize()) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(
                        Brush.verticalGradient(
                            listOf(Color.Black.copy(alpha = 0.55f), Color.Transparent)
                        )
                    )
                    .padding(horizontal = 20.dp, vertical = 18.dp)
            ) {
                Text(
                    text = stringResource(R.string.onboarding_crop_title),
                    fontSize = 20.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = Color.White
                )
            }
            Spacer(modifier = Modifier.weight(1f))
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(
                        Brush.verticalGradient(
                            listOf(Color.Transparent, Color.Black.copy(alpha = 0.65f))
                        )
                    )
                    .padding(horizontal = 20.dp, vertical = 18.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                OutlinedButton(
                    onClick = onCancel,
                    modifier = Modifier.weight(1f).height(50.dp)
                ) {
                    Text(stringResource(R.string.cancel), color = Color.White)
                }
                Button(
                    onClick = {
                        if (boxSide > 0f) {
                            onDone(cropSquare(bitmap, zoom, offset, canvas, boxSide))
                        }
                    },
                    modifier = Modifier.weight(1f).height(50.dp)
                ) {
                    Text(stringResource(R.string.onboarding_crop_done))
                }
            }
        }
    }
}

/** Maps the square on screen back to pixels in the photo and returns a 512px square. */
private fun cropSquare(
    bitmap: Bitmap,
    zoom: Float,
    offset: Offset,
    canvas: IntSize,
    boxSide: Float
): Bitmap {
    val scale = max(canvas.width / bitmap.width.toFloat(), canvas.height / bitmap.height.toFloat()) * zoom
    val cropSize = (boxSide / scale).coerceAtLeast(1f)
    val left = (bitmap.width / 2f - cropSize / 2f - offset.x / scale)
        .coerceIn(0f, (bitmap.width - cropSize).coerceAtLeast(0f))
    val top = (bitmap.height / 2f - cropSize / 2f - offset.y / scale)
        .coerceIn(0f, (bitmap.height - cropSize).coerceAtLeast(0f))
    val side = cropSize.toInt().coerceAtLeast(1)
    val square = Bitmap.createBitmap(bitmap, left.toInt(), top.toInt(), side, side)
    return Bitmap.createScaledBitmap(square, 512, 512, true)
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
