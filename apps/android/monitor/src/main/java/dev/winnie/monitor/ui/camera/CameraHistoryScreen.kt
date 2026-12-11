package dev.winnie.monitor.ui.camera

import android.widget.MediaController
import android.widget.VideoView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.key
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import dev.winnie.monitor.R
import dev.winnie.monitor.data.CameraSegment
import java.io.File
import java.util.Locale

/**
 * The recorded minutes of one day: a player on top, the list of minutes below.
 *
 * The list is newest first, and every row shows how many people the detector
 * saw in that minute, so an interesting minute can be found by scrolling
 * instead of playing the whole day. A minute is small enough to download and
 * hand to a [VideoView] as a file, which every ROM plays.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CameraHistoryScreen(
    state: MonitorUiState,
    onBack: () -> Unit,
    onRefresh: () -> Unit,
    onSelectDay: (String) -> Unit,
    onPlay: (CameraSegment) -> Unit,
) {
    LaunchedEffect(Unit) { onRefresh() }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(R.string.monitor_history)) },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(
                            painterResource(R.drawable.ic_back),
                            contentDescription = stringResource(R.string.common_back),
                        )
                    }
                },
                actions = {
                    IconButton(onClick = onRefresh) {
                        Icon(
                            painterResource(R.drawable.ic_refresh),
                            contentDescription = stringResource(R.string.common_refresh),
                        )
                    }
                },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            PlayerBox(file = state.playing, segment = state.playingSegment)

            Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                DayPicker(
                    days = state.days.map { it.date },
                    selected = state.day,
                    onSelect = onSelectDay,
                )
            }

            if (state.clipBusy) {
                LinearProgressIndicator(Modifier.fillMaxWidth())
            }

            state.error?.let { message ->
                Text(
                    text = message,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                )
            }

            when {
                state.loadingSegments && state.segments.isEmpty() -> Box(
                    modifier = Modifier.fillMaxSize(),
                    contentAlignment = Alignment.Center,
                ) { CircularProgressIndicator() }

                state.segments.isEmpty() -> Text(
                    text = if (state.days.isEmpty()) {
                        stringResource(R.string.monitor_no_days)
                    } else {
                        stringResource(R.string.monitor_no_clips)
                    },
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(16.dp),
                )

                else -> LazyColumn(
                    modifier = Modifier.weight(1f).fillMaxWidth(),
                    contentPadding = PaddingValues(start = 16.dp, top = 4.dp, end = 16.dp, bottom = 24.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    items(state.segments.asReversed(), key = { it.file }) { segment ->
                        SegmentRow(segment = segment, onPlay = { onPlay(segment) })
                    }
                }
            }
        }
    }
}

@Composable
private fun PlayerBox(file: File?, segment: CameraSegment?) {
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .aspectRatio(4f / 3f)
            .padding(horizontal = 16.dp, vertical = 8.dp)
            .clip(RoundedCornerShape(12.dp))
            .background(Color.Black),
        contentAlignment = Alignment.Center,
    ) {
        if (file != null) {
            key(file) {
                AndroidView(
                    modifier = Modifier.fillMaxSize(),
                    factory = { context ->
                        VideoView(context).apply {
                            setMediaController(
                                MediaController(context).also { it.setAnchorView(this) },
                            )
                            setVideoPath(file.absolutePath)
                            start()
                        }
                    },
                    onRelease = { it.stopPlayback() },
                )
            }
        } else {
            Text(
                text = stringResource(R.string.monitor_select_clip),
                color = Color.White.copy(alpha = 0.7f),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        if (segment != null) {
            Surface(
                color = Color.Black.copy(alpha = 0.55f),
                contentColor = Color.White,
                shape = RoundedCornerShape(50),
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .padding(8.dp),
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 3.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text(
                        text = segmentTime(segment.start),
                        style = MaterialTheme.typography.labelMedium,
                    )
                    Text(
                        text = pluralStringResource(
                            R.plurals.monitor_people,
                            segment.people,
                            segment.people,
                        ),
                        style = MaterialTheme.typography.labelMedium,
                        color = Color(0xFFFFD54F),
                    )
                }
            }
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
                    Badge(
                        text = pluralStringResource(
                            R.plurals.monitor_people,
                            segment.people,
                            segment.people,
                        ),
                        highlighted = segment.people > 0,
                    )
                    if (segment.static) {
                        Badge(stringResource(R.string.monitor_static))
                    }
                    if (!segment.complete) {
                        Badge(stringResource(R.string.monitor_partial))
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
                contentDescription = stringResource(R.string.monitor_play),
                tint = MaterialTheme.colorScheme.primary,
            )
        }
    }
}

@Composable
private fun Badge(text: String, highlighted: Boolean = false) {
    Surface(
        color = if (highlighted) {
            MaterialTheme.colorScheme.tertiaryContainer
        } else {
            MaterialTheme.colorScheme.secondaryContainer
        },
        contentColor = if (highlighted) {
            MaterialTheme.colorScheme.onTertiaryContainer
        } else {
            MaterialTheme.colorScheme.onSecondaryContainer
        },
        shape = RoundedCornerShape(50),
    ) {
        Text(
            text = text,
            style = MaterialTheme.typography.labelSmall,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
        )
    }
}

private fun segmentTime(start: String): String =
    if (start.length >= 16) start.substring(11, 16) else start

private fun formatBytes(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> String.format(Locale.getDefault(), "%.1f KB", bytes / 1024.0)
    else -> String.format(Locale.getDefault(), "%.1f MB", bytes / (1024.0 * 1024))
}
