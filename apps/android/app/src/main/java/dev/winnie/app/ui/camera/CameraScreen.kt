package dev.winnie.app.ui.camera

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import dev.winnie.app.AppContainer
import dev.winnie.app.R
import dev.winnie.app.data.CameraStatus
import java.io.File
import java.util.Locale

/**
 * The camera tab, live only.
 *
 * "Live" is a polled JPEG rather than a video: the source is 3 fps, so a frame
 * every half second is the same picture a player would show, with none of the
 * buffer management. The tab also owns the monitoring switch, because turning
 * the camera off is a privacy action the owner takes while watching.
 *
 * Recorded minutes are a separate screen ([CameraHistoryScreen]) reached from
 * the toolbar; the phone layout cannot put a player next to a long list the way
 * the console does.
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

    var showHistory by rememberSaveable { mutableStateOf(false) }
    var confirmOff by remember { mutableStateOf(false) }

    // The loop belongs to the screen, not the view model: leaving the tab must
    // stop decoding frames, and coming back must start again.
    DisposableEffect(Unit) {
        viewModel.startLive()
        onDispose { viewModel.stopLive() }
    }

    LaunchedEffect(Unit) { viewModel.refresh() }

    BackHandler(enabled = showHistory) { showHistory = false }

    if (showHistory) {
        CameraHistoryScreen(
            state = state,
            onBack = { showHistory = false },
            onRefresh = viewModel::refresh,
            onSelectDay = viewModel::selectDay,
            onPlay = viewModel::play,
        )
    } else {
        if (confirmOff) {
            AlertDialog(
                onDismissRequest = { confirmOff = false },
                title = { Text(stringResource(R.string.camera_turn_off_title)) },
                text = { Text(stringResource(R.string.camera_turn_off_message)) },
                confirmButton = {
                    TextButton(
                        onClick = {
                            confirmOff = false
                            viewModel.toggleMonitoring()
                        },
                    ) {
                        Text(stringResource(R.string.camera_turn_off))
                    }
                },
                dismissButton = {
                    TextButton(onClick = { confirmOff = false }) {
                        Text(stringResource(R.string.common_cancel))
                    }
                },
            )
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
                        IconButton(onClick = { showHistory = true }) {
                            Icon(
                                painterResource(R.drawable.ic_history),
                                contentDescription = stringResource(R.string.camera_history),
                            )
                        }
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
                        monitoringBusy = state.monitoringBusy,
                        onToggleMonitoring = {
                            if (state.status?.camera == "paused") {
                                viewModel.toggleMonitoring()
                            } else {
                                confirmOff = true
                            }
                        },
                    )
                }

                item {
                    LiveFrame(
                        frame = state.frame,
                        people = state.status?.people ?: 0,
                        frameTime = state.status?.lastFrameAt?.let(::clockOf),
                        paused = state.status?.camera == "paused",
                        unavailable = state.status?.camera == "error",
                    )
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
            }
        }
    }
}

@Composable
private fun StatusCard(
    status: CameraStatus?,
    frameError: String?,
    monitoringBusy: Boolean,
    onToggleMonitoring: () -> Unit,
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            val paused = status?.camera == "paused"
            val activity = when (status?.activity) {
                "still" -> stringResource(R.string.camera_activity_still)
                "moving" -> stringResource(R.string.camera_activity_moving)
                else -> stringResource(R.string.camera_activity_away)
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = if (paused) {
                        stringResource(R.string.camera_monitoring_off)
                    } else {
                        activity
                    },
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f),
                )
                if (status != null && status.camera != "running" && !paused) {
                    Text(
                        text = status.camera,
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.error,
                    )
                }
            }
            Spacer(Modifier.height(4.dp))
            Text(
                text = if (paused) {
                    stringResource(R.string.camera_monitoring_off_hint)
                } else {
                    stringResource(R.string.camera_people, status?.people ?: 0)
                },
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (status?.diskFreeBytes != null && !paused) {
                Text(
                    text = stringResource(
                        R.string.camera_disk_free,
                        formatGigabytes(status.diskFreeBytes),
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (frameError != null && !paused) {
                Text(
                    text = frameError,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier.padding(top = 4.dp),
                )
            }
            Spacer(Modifier.height(12.dp))
            FilledTonalButton(
                onClick = onToggleMonitoring,
                enabled = !monitoringBusy && status != null,
                modifier = Modifier.fillMaxWidth(),
            ) {
                if (monitoringBusy) {
                    CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                } else {
                    Text(
                        stringResource(
                            if (paused) R.string.camera_turn_on else R.string.camera_turn_off,
                        ),
                    )
                }
            }
        }
    }
}

@Composable
private fun LiveFrame(
    frame: ImageBitmap?,
    people: Int,
    frameTime: String?,
    paused: Boolean,
    unavailable: Boolean,
) {
    val shape = RoundedCornerShape(12.dp)
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .aspectRatio(4f / 3f)
            .clip(shape)
            .background(Color.Black),
        contentAlignment = Alignment.Center,
    ) {
        when {
            paused -> Text(
                text = stringResource(R.string.camera_monitoring_off),
                color = Color.White.copy(alpha = 0.7f),
                style = MaterialTheme.typography.bodyMedium,
            )
            frame != null -> {
                Image(
                    bitmap = frame,
                    contentDescription = stringResource(R.string.camera_live),
                    contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxSize(),
                )
                Surface(
                    color = Color.Black.copy(alpha = 0.55f),
                    contentColor = Color.White,
                    shape = RoundedCornerShape(50),
                    modifier = Modifier
                        .align(Alignment.BottomStart)
                        .padding(8.dp),
                ) {
                    Text(
                        text = stringResource(R.string.camera_people, people),
                        style = MaterialTheme.typography.labelSmall,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                    )
                }
                if (frameTime != null) {
                    Surface(
                        color = Color.Black.copy(alpha = 0.55f),
                        contentColor = Color.White,
                        shape = RoundedCornerShape(50),
                        modifier = Modifier
                            .align(Alignment.TopEnd)
                            .padding(8.dp),
                    ) {
                        Text(
                            text = frameTime,
                            style = MaterialTheme.typography.labelSmall,
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                        )
                    }
                }
            }
            else -> Text(
                text = stringResource(
                    if (unavailable) R.string.camera_not_available else R.string.camera_waiting,
                ),
                color = Color.White.copy(alpha = 0.7f),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

private fun formatGigabytes(bytes: Long): String =
    String.format(Locale.getDefault(), "%.1f GB", bytes / (1024.0 * 1024 * 1024))

/**
 * HH:mm:ss from the daemon's local-time ISO string (`2026-12-07T20:41:54`).
 *
 * The live view shows the *frame's* time, not the phone's clock: the two drift
 * apart the moment the camera stops, and a ticking clock over a frozen picture
 * would claim the room is still being watched.
 */
private fun clockOf(timestamp: String): String? =
    if (timestamp.length >= 19) timestamp.substring(11, 19) else null
