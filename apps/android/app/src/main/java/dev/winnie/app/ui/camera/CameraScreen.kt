package dev.winnie.app.ui.camera

import android.widget.MediaController
import android.widget.VideoView
import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import dev.winnie.app.AppContainer
import dev.winnie.app.R
import dev.winnie.app.data.CameraSegment
import dev.winnie.app.data.CameraStatus
import java.io.File
import java.util.Locale

/**
 * The camera tab: one live frame and the recorded minutes of a day.
 *
 * There is no video element for "live": the source is 3 fps, so a frame every
 * half second is the same picture a player would show, with none of the buffer
 * management. A recorded minute is a local MP4 handed to a [VideoView] in a
 * dialog, because a minute is small enough to download and every ROM plays a
 * file.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CameraScreen(
    container: AppContainer,
    bottomBar: @Composable () -> Unit,
) {
    val clipDir = File(LocalContext.current.cacheDir, "camera")
    val viewModel: CameraViewModel = viewModel(
        factory = viewModelFactory {
            initializer { CameraViewModel(container.sessions, clipDir) }
        },
    )
    val state by viewModel.state.collectAsStateWithLifecycle()

    // The loop belongs to the screen, not the view model: leaving the tab must
    // stop decoding frames, and coming back must start again.
    DisposableEffect(Unit) {
        viewModel.startLive()
        onDispose { viewModel.stopLive() }
    }

    LaunchedEffect(Unit) { viewModel.refresh() }

    state.playing?.let { file ->
        ClipDialog(file = file, onDismiss = viewModel::stopPlayback)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Text(
                        text = stringResource(R.string.camera_title),
                        maxLines = 1,
                        softWrap = false,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
                actions = {
                    IconButton(onClick = viewModel::refresh) {
                        Icon(
                            painterResource(R.drawable.ic_refresh),
                            contentDescription = stringResource(R.string.common_refresh),
                        )
                    }
                },
            )
        },
        bottomBar = bottomBar,
    ) { padding ->
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(padding),
            contentPadding = PaddingValues(start = 16.dp, top = 8.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                StatusCard(
                    status = state.status,
                    frameError = state.frameError,
                )
            }

            item {
                LiveFrame(state.frame)
            }

            if (state.error != null) {
                item {
                    Text(
                        text = state.error.orEmpty(),
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }

            if (state.clipBusy) {
                item { LinearProgressIndicator(Modifier.fillMaxWidth()) }
            }

            item {
                DayPicker(
                    days = state.days.map { it.date },
                    selected = state.day,
                    onSelect = viewModel::selectDay,
                )
            }

            if (state.loadingSegments && state.segments.isEmpty()) {
                item {
                    Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(modifier = Modifier.size(28.dp))
                    }
                }
            }

            if (!state.loadingSegments && state.segments.isEmpty()) {
                item {
                    Text(
                        text = if (state.days.isEmpty()) {
                            stringResource(R.string.camera_no_days)
                        } else {
                            stringResource(R.string.camera_no_clips)
                        },
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(vertical = 24.dp),
                    )
                }
            }

            items(state.segments, key = { it.file }) { segment ->
                SegmentRow(segment = segment, onPlay = { viewModel.play(segment) })
            }
        }
    }
}

@Composable
private fun StatusCard(status: CameraStatus?, frameError: String?) {
    Card(modifier = Modifier.fillMaxWidth().animateContentSize()) {
        Column(Modifier.padding(16.dp)) {
            val activity = when (status?.activity) {
                "still" -> stringResource(R.string.camera_activity_still)
                "moving" -> stringResource(R.string.camera_activity_moving)
                else -> stringResource(R.string.camera_activity_away)
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = activity,
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f),
                )
                if (status != null && status.camera != "running") {
                    Text(
                        text = status.camera,
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.error,
                    )
                }
            }
            Spacer(Modifier.height(4.dp))
            Text(
                text = stringResource(R.string.camera_people, status?.people ?: 0),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (status?.diskFreeBytes != null) {
                Text(
                    text = stringResource(
                        R.string.camera_disk_free,
                        formatGigabytes(status.diskFreeBytes),
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (frameError != null) {
                Text(
                    text = frameError,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier.padding(top = 4.dp),
                )
            }
        }
    }
}

@Composable
private fun LiveFrame(frame: ImageBitmap?) {
    val shape = RoundedCornerShape(12.dp)
    if (frame != null) {
        androidx.compose.foundation.Image(
            bitmap = frame,
            contentDescription = stringResource(R.string.camera_live),
            contentScale = ContentScale.Fit,
            modifier = Modifier
                .fillMaxWidth()
                .aspectRatio(4f / 3f)
                .clip(shape)
                .background(Color.Black),
        )
    } else {
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .aspectRatio(4f / 3f)
                .clip(shape)
                .background(Color.Black),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                text = stringResource(R.string.camera_waiting),
                color = Color.White.copy(alpha = 0.7f),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

@Composable
private fun DayPicker(
    days: List<String>,
    selected: String?,
    onSelect: (String) -> Unit,
) {
    if (days.isEmpty()) return
    LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        items(days, key = { it }) { day ->
            FilterChip(
                selected = day == selected,
                onClick = { onSelect(day) },
                label = { Text(day.substringAfter('-').replace('-', '/')) },
            )
        }
    }
}

@Composable
private fun SegmentRow(segment: CameraSegment, onPlay: () -> Unit) {
    Card(onClick = onPlay, modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = segmentTime(segment.start),
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.width(64.dp),
            )
            Column(Modifier.weight(1f)) {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (segment.static) {
                        Badge(stringResource(R.string.camera_static))
                    }
                    if (!segment.complete) {
                        Badge(stringResource(R.string.camera_partial))
                    }
                }
                Text(
                    text = formatBytes(segment.bytes),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Icon(
                painter = painterResource(R.drawable.ic_play),
                contentDescription = stringResource(R.string.camera_play),
                tint = MaterialTheme.colorScheme.primary,
            )
        }
    }
}

@Composable
private fun Badge(text: String) {
    Surface(
        color = MaterialTheme.colorScheme.secondaryContainer,
        contentColor = MaterialTheme.colorScheme.onSecondaryContainer,
        shape = RoundedCornerShape(50),
    ) {
        Text(
            text = text,
            style = MaterialTheme.typography.labelSmall,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
        )
    }
}

@Composable
private fun ClipDialog(file: File, onDismiss: () -> Unit) {
    Dialog(onDismissRequest = onDismiss) {
        Surface(color = Color.Black, shape = RoundedCornerShape(12.dp)) {
            AndroidView(
                modifier = Modifier.fillMaxWidth().aspectRatio(4f / 3f),
                factory = { context ->
                    VideoView(context).apply {
                        setMediaController(MediaController(context).also { it.setAnchorView(this) })
                        setVideoPath(file.absolutePath)
                        start()
                    }
                },
                onRelease = { it.stopPlayback() },
            )
        }
    }
}

private fun segmentTime(start: String): String =
    if (start.length >= 16) start.substring(11, 16) else start

private fun formatBytes(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> String.format(Locale.getDefault(), "%.1f KB", bytes / 1024.0)
    else -> String.format(Locale.getDefault(), "%.1f MB", bytes / (1024.0 * 1024))
}

private fun formatGigabytes(bytes: Long): String =
    String.format(Locale.getDefault(), "%.1f GB", bytes / (1024.0 * 1024 * 1024))
