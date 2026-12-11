package dev.winnie.monitor.ui.camera

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import dev.winnie.monitor.AppContainer
import dev.winnie.monitor.R
import dev.winnie.monitor.data.CameraStatus
import dev.winnie.senses.audio.AudioMode
import dev.winnie.senses.audio.RoomAudioSession
import dev.winnie.senses.audio.RoomAudioState
import dev.winnie.senses.audio.ui.CallBar
import java.io.File
import java.util.Locale

/**
 * The monitor screen.
 *
 * "Live" is a polled JPEG rather than a video: the source is 3 fps, so a frame
 * every half second is the same picture a player would show, with none of the
 * buffer management. The screen also owns the monitoring switch, because
 * turning the camera off is a privacy action the owner takes while watching.
 *
 * Recorded minutes are a separate screen ([CameraHistoryScreen]) reached from
 * the toolbar; the phone layout cannot put a player next to a long list the way
 * the console does.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MonitorHome(
    container: AppContainer,
    onSignOut: () -> Unit,
) {
    val context = LocalContext.current
    val clipDir = File(context.cacheDir, "camera")
    val viewModel: MonitorViewModel = viewModel(
        factory = viewModelFactory {
            initializer { MonitorViewModel(container.sessions, clipDir) }
        },
    )
    val state by viewModel.state.collectAsStateWithLifecycle()

    val endpoint = remember { container.sessions.audioEndpoint() }
    var showHistory by rememberSaveable { mutableStateOf(false) }
    var confirmOff by remember { mutableStateOf(false) }
    var menuOpen by remember { mutableStateOf(false) }
    var keepScreenOn by remember { mutableStateOf(container.settings.keepScreenOn) }
    var listenSession by remember { mutableStateOf<RoomAudioSession?>(null) }
    var listenState by remember { mutableStateOf(RoomAudioState()) }
    var callSession by remember { mutableStateOf<RoomAudioSession?>(null) }
    var callState by remember { mutableStateOf(RoomAudioState()) }
    var audioError by remember { mutableStateOf<String?>(null) }
    val micDenied = stringResource(R.string.monitor_mic_denied)

    LaunchedEffect(listenSession) {
        val session = listenSession ?: return@LaunchedEffect
        session.state.collect { listenState = it }
    }
    DisposableEffect(listenSession) {
        val session = listenSession
        onDispose { session?.stop() }
    }
    LaunchedEffect(callSession) {
        val session = callSession ?: return@LaunchedEffect
        session.state.collect { callState = it }
    }
    val latestCall by rememberUpdatedState(callSession)
    DisposableEffect(Unit) {
        onDispose { latestCall?.stop() }
    }

    fun stopCall() {
        callSession?.stop()
        callSession = null
        callState = RoomAudioState()
    }

    fun startCallSession() {
        if (callSession != null) return
        if (container.sessions.audioEndpoint() == null) return
        // Two downlinks would play the room twice and feed the camera speaker
        // back into its own microphone; the call replaces the listen stream.
        listenSession?.stop()
        listenSession = null
        listenState = RoomAudioState()
        audioError = null
        val audioEndpoint = container.sessions.audioEndpoint() ?: return
        val session = RoomAudioSession(context, audioEndpoint, AudioMode.CALL)
        callSession = session
        session.start()
    }

    val micPermission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) startCallSession() else audioError = micDenied
    }

    fun startCall() {
        if (callSession != null) return
        val granted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.RECORD_AUDIO,
        ) == PackageManager.PERMISSION_GRANTED
        if (granted) {
            startCallSession()
        } else {
            micPermission.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    fun toggleCall() {
        if (callSession != null) stopCall() else startCall()
    }

    fun toggleListen() {
        stopCall()
        val current = listenSession
        if (current != null) {
            current.stop()
            listenSession = null
            listenState = RoomAudioState()
            return
        }
        val audioEndpoint = container.sessions.audioEndpoint() ?: return
        audioError = null
        val session = RoomAudioSession(context, audioEndpoint, AudioMode.LISTEN)
        listenSession = session
        session.start()
    }

    // The privacy switch is the camera release; listeners and calls go with it.
    LaunchedEffect(state.status?.camera) {
        if (state.status?.camera == "paused") {
            listenSession?.stop()
            listenSession = null
            stopCall()
        }
    }
    LaunchedEffect(showHistory) {
        if (showHistory) stopCall()
    }

    // A monitor that dims after 30 seconds is not watching anything. The
    // window flag follows the setting and is cleared when the app is gone.
    val view = LocalView.current
    DisposableEffect(keepScreenOn) {
        view.keepScreenOn = keepScreenOn
        onDispose { view.keepScreenOn = false }
    }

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
                title = { Text(stringResource(R.string.monitor_turn_off_title)) },
                text = { Text(stringResource(R.string.monitor_turn_off_message)) },
                confirmButton = {
                    TextButton(
                        onClick = {
                            confirmOff = false
                            viewModel.toggleMonitoring()
                        },
                    ) {
                        Text(stringResource(R.string.monitor_turn_off))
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
                            text = stringResource(R.string.monitor_title),
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                        )
                    },
                    actions = {
                        IconButton(
                            onClick = ::toggleListen,
                            enabled = state.status != null &&
                                state.status?.camera != "paused",
                        ) {
                            Icon(
                                painterResource(
                                    if (listenSession != null) {
                                        R.drawable.ic_volume_off
                                    } else {
                                        R.drawable.ic_volume_up
                                    },
                                ),
                                contentDescription = stringResource(
                                    if (listenSession != null) {
                                        R.string.monitor_listen_stop
                                    } else {
                                        R.string.monitor_listen
                                    },
                                ),
                                tint = if (listenSession != null) {
                                    MaterialTheme.colorScheme.primary
                                } else {
                                    MaterialTheme.colorScheme.onSurfaceVariant
                                },
                            )
                        }
                        IconButton(onClick = { showHistory = true }) {
                            Icon(
                                painterResource(R.drawable.ic_history),
                                contentDescription = stringResource(R.string.monitor_history),
                            )
                        }
                        IconButton(onClick = viewModel::refresh) {
                            Icon(
                                painterResource(R.drawable.ic_refresh),
                                contentDescription = stringResource(R.string.common_refresh),
                            )
                        }
                        Box {
                            IconButton(onClick = { menuOpen = true }) {
                                Icon(
                                    painterResource(R.drawable.ic_more_vert),
                                    contentDescription = stringResource(R.string.monitor_more),
                                )
                            }
                            DropdownMenu(
                                expanded = menuOpen,
                                onDismissRequest = { menuOpen = false },
                            ) {
                                DropdownMenuItem(
                                    text = {
                                        Text(stringResource(R.string.monitor_keep_screen_on))
                                    },
                                    trailingIcon = {
                                        if (keepScreenOn) Text("✓")
                                    },
                                    onClick = {
                                        keepScreenOn = !keepScreenOn
                                        container.settings.keepScreenOn = keepScreenOn
                                    },
                                )
                                HorizontalDivider()
                                DropdownMenuItem(
                                    text = { Text(stringResource(R.string.monitor_sign_out)) },
                                    onClick = {
                                        menuOpen = false
                                        onSignOut()
                                    },
                                )
                            }
                        }
                    },
                )
            },
        ) { padding ->
            LiveContent(
                state = state,
                audioError = audioError ?: listenState.error,
                callState = callState,
                callActive = callSession != null,
                modifier = Modifier
                    .fillMaxSize()
                    .padding(padding),
                onToggleCall = ::toggleCall,
                onToggleMonitoring = {
                    if (state.status?.camera == "paused") {
                        viewModel.toggleMonitoring()
                    } else {
                        confirmOff = true
                    }
                },
            )
        }
    }

    // Polling belongs to the screen's started state, not to the ViewModel: a
    // phone put down or the history screen must not keep decoding frames.  A
    // call keeps the picture, because the call controls sit under it.
    LifecycleStartEffect(showHistory) {
        if (!showHistory) {
            viewModel.refresh()
            viewModel.startLive()
        }
        onStopOrDispose { viewModel.stopLive() }
    }
}

@Composable
internal fun LiveContent(
    state: MonitorUiState,
    audioError: String?,
    callState: RoomAudioState,
    callActive: Boolean,
    modifier: Modifier,
    onToggleCall: () -> Unit,
    onToggleMonitoring: () -> Unit,
) {
    LazyColumn(
        modifier = modifier,
        contentPadding = PaddingValues(start = 16.dp, top = 8.dp, end = 16.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            StatusCard(
                status = state.status,
                frameError = state.frameError,
                monitoringBusy = state.monitoringBusy,
                onToggleMonitoring = onToggleMonitoring,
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

        item {
            CallBar(
                state = callState,
                active = callActive,
                enabled = state.status != null && state.status?.camera != "paused",
                onToggle = onToggleCall,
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

        if (audioError != null) {
            item {
                Text(
                    text = audioError,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodyMedium,
                )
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
                "still" -> stringResource(R.string.monitor_activity_still)
                "moving" -> stringResource(R.string.monitor_activity_moving)
                else -> stringResource(R.string.monitor_activity_away)
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = if (paused) {
                        stringResource(R.string.monitor_off)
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
                    stringResource(R.string.monitor_off_hint)
                } else {
                    pluralStringResource(
                        R.plurals.monitor_people,
                        status?.people ?: 0,
                        status?.people ?: 0,
                    )
                },
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (status?.diskFreeBytes != null && !paused) {
                Text(
                    text = stringResource(
                        R.string.monitor_disk_free,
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
                            if (paused) R.string.monitor_turn_on else R.string.monitor_turn_off,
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
                text = stringResource(R.string.monitor_off),
                color = Color.White.copy(alpha = 0.7f),
                style = MaterialTheme.typography.bodyMedium,
            )

            frame != null -> {
                Image(
                    bitmap = frame,
                    contentDescription = stringResource(R.string.monitor_live),
                    contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxSize(),
                )
                Surface(
                    color = Color.Black.copy(alpha = 0.55f),
                    contentColor = Color(0xFFFF5252),
                    shape = RoundedCornerShape(50),
                    modifier = Modifier
                        .align(Alignment.TopStart)
                        .padding(8.dp),
                ) {
                    Text(
                        text = stringResource(R.string.monitor_live_badge),
                        style = MaterialTheme.typography.labelSmall,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                    )
                }
                Surface(
                    color = Color.Black.copy(alpha = 0.55f),
                    contentColor = Color.White,
                    shape = RoundedCornerShape(50),
                    modifier = Modifier
                        .align(Alignment.BottomStart)
                        .padding(8.dp),
                ) {
                    Text(
                        text = pluralStringResource(
                            R.plurals.monitor_people,
                            people,
                            people,
                        ),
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
                    if (unavailable) R.string.monitor_not_available else R.string.monitor_waiting,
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
