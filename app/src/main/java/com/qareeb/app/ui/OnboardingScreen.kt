package com.qareeb.app.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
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
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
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
    val version = remember { appVersion(context) }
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

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { picked ->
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

                Spacer(modifier = Modifier.height(20.dp))
                IntroCard(version)
                Spacer(modifier = Modifier.height(22.dp))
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
                        // GetContent returns the moment one photo is tapped. The newer photo picker
                        // on this phone keeps a "تم" button even for a single photo, which is the
                        // extra tap he kept hitting.
                        picker.launch("image/*")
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

/**
 * What the app does, in plain words and large type. This is what the permissions screen used to
 * occupy: an introduction instead of a wall of system dialogs.
 */
@Composable
private fun IntroCard(version: String) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(24.dp))
            .background(Color.White.copy(alpha = 0.06f))
            .border(1.dp, Color.White.copy(alpha = 0.10f), RoundedCornerShape(24.dp))
            .padding(horizontal = 20.dp, vertical = 20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        IntroLine(stringResource(R.string.intro_1))
        IntroLine(stringResource(R.string.intro_2))
        IntroLine(stringResource(R.string.intro_3))
        Spacer(modifier = Modifier.height(2.dp))
        Text(
            text = stringResource(R.string.intro_developer_version, version),
            fontSize = 16.sp,
            fontWeight = FontWeight.SemiBold,
            color = MaterialTheme.colorScheme.primary
        )
    }
}

@Composable
private fun IntroLine(text: String) {
    Text(
        text = text,
        fontSize = 18.sp,
        lineHeight = 28.sp,
        color = Color.White.copy(alpha = 0.92f)
    )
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

/** Where the photo sits inside the crop screen: pinch zoom, plus the drag offset in pixels. */
private data class CropTransform(val zoom: Float = 1f, val offset: Offset = Offset.Zero)

/**
 * Crop and zoom the photo inside a circle, because that is how the avatar is shown everywhere.
 *
 * The photo covers the whole screen and the circle sits on top of it, dimmed outside. The
 * transform is held in one state object that the gesture handler reads on every event, and it is
 * clamped so the picture always covers the circle: no background can show inside it at any zoom
 * or drag. What gets saved is the square that contains the circle.
 */
@Composable
private fun PhotoCropScreen(bitmap: Bitmap, onCancel: () -> Unit, onDone: (Bitmap) -> Unit) {
    val accent = MaterialTheme.colorScheme.primary
    val transform = remember { mutableStateOf(CropTransform()) }
    var canvas by remember { mutableStateOf(IntSize.Zero) }

    val width = canvas.width.toFloat()
    val height = canvas.height.toFloat()
    val circle = min(width, height) * 0.86f
    val circleLeft = (width - circle) / 2f
    val circleTop = (height - circle) / 2f
    val base = if (width > 0f && height > 0f) {
        max(width / bitmap.width, height / bitmap.height)
    } else {
        1f
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black)
            .onSizeChanged { canvas = it }
            .pointerInput(bitmap, canvas, circle) {
                if (canvas.width == 0 || canvas.height == 0 || circle <= 0f) return@pointerInput
                detectTransformGestures { centroid, pan, gestureZoom, _ ->
                    val current = transform.value
                    val zoom = (current.zoom * gestureZoom).coerceIn(1f, 6f)
                    val scale = base * zoom
                    val maxX = ((bitmap.width * scale - circle) / 2f).coerceAtLeast(0f)
                    val maxY = ((bitmap.height * scale - circle) / 2f).coerceAtLeast(0f)
                    // Keep the point under the fingers where it is while the photo zooms, which is
                    // what makes a pinch feel like it is grabbing the picture.
                    val ratio = zoom / current.zoom
                    val anchorX = (centroid.x - width / 2f) * (1f - ratio) + current.offset.x * ratio
                    val anchorY = (centroid.y - height / 2f) * (1f - ratio) + current.offset.y * ratio
                    transform.value = CropTransform(
                        zoom = zoom,
                        offset = Offset(
                            (anchorX + pan.x).coerceIn(-maxX, maxX),
                            (anchorY + pan.y).coerceIn(-maxY, maxY)
                        )
                    )
                }
            }
    ) {
        val placement = transform.value
        Image(
            bitmap = bitmap.asImageBitmap(),
            contentDescription = null,
            contentScale = ContentScale.Crop,
            modifier = Modifier
                .fillMaxSize()
                .graphicsLayer(
                    scaleX = placement.zoom,
                    scaleY = placement.zoom,
                    translationX = placement.offset.x,
                    translationY = placement.offset.y
                )
        )

        if (circle > 0f) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val oval = Rect(circleLeft, circleTop, circleLeft + circle, circleTop + circle)
                // Everything outside the circle goes dim; everything inside stays untouched.
                val shade = Path().apply {
                    fillType = PathFillType.EvenOdd
                    addRect(Rect(0f, 0f, size.width, size.height))
                    addOval(oval)
                }
                drawPath(shade, Color.Black.copy(alpha = 0.6f))

                clipPath(Path().apply { addOval(oval) }) {
                    val line = accent.copy(alpha = 0.45f)
                    val thin = 1.dp.toPx()
                    for (i in 1..2) {
                        val x = circleLeft + circle * i / 3f
                        drawLine(line, Offset(x, circleTop), Offset(x, circleTop + circle), thin)
                        val y = circleTop + circle * i / 3f
                        drawLine(line, Offset(circleLeft, y), Offset(circleLeft + circle, y), thin)
                    }
                }

                drawCircle(
                    color = accent,
                    radius = circle / 2f,
                    center = Offset(circleLeft + circle / 2f, circleTop + circle / 2f),
                    style = Stroke(width = 2.dp.toPx())
                )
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
                        if (circle > 0f) {
                            onDone(cropToSquare(bitmap, transform.value, canvas, circle))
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

/** Maps the circle on screen back to pixels in the photo and returns the square around it. */
private fun cropToSquare(
    bitmap: Bitmap,
    transform: CropTransform,
    canvas: IntSize,
    circle: Float
): Bitmap {
    val base = max(canvas.width / bitmap.width.toFloat(), canvas.height / bitmap.height.toFloat())
    val scale = base * transform.zoom
    val side = (circle / scale).coerceIn(1f, min(bitmap.width, bitmap.height).toFloat())
    val left = (bitmap.width / 2f - side / 2f - transform.offset.x / scale)
        .coerceIn(0f, (bitmap.width - side).coerceAtLeast(0f))
    val top = (bitmap.height / 2f - side / 2f - transform.offset.y / scale)
        .coerceIn(0f, (bitmap.height - side).coerceAtLeast(0f))
    val px = side.toInt().coerceAtLeast(1)
    val square = Bitmap.createBitmap(bitmap, left.toInt(), top.toInt(), px, px)
    // The square around the circle; the avatar clips it to a circle wherever it is drawn.
    return Bitmap.createScaledBitmap(square, 1024, 1024, true)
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
