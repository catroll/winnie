package dev.winnie.senses.audio.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import dev.winnie.senses.audio.R
import dev.winnie.senses.audio.RoomAudioState
import java.util.Locale

/**
 * The call surface: status, hold-to-talk, mute and hang up.
 *
 * It is a plain composable over [RoomAudioState] rather than the session
 * itself, so both APKs can render it and a screenshot test can drive every
 * state without a microphone.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CallScreen(
    state: RoomAudioState,
    onTalkStart: () -> Unit,
    onTalkEnd: () -> Unit,
    onToggleMute: () -> Unit,
    onEnd: () -> Unit,
) {
    val view = LocalView.current
    DisposableEffect(Unit) {
        val previous = view.keepScreenOn
        view.keepScreenOn = true
        onDispose { view.keepScreenOn = previous }
    }

    val connected = state.phase == RoomAudioState.Phase.Connected
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(R.string.call_title)) },
                navigationIcon = {
                    IconButton(onClick = onEnd) {
                        Text("✕")
                    }
                },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(horizontal = 24.dp, vertical = 16.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
        ) {
            Text(
                text = statusText(state),
                style = MaterialTheme.typography.titleLarge,
                textAlign = TextAlign.Center,
            )
            Spacer(Modifier.height(8.dp))
            Text(
                text = formatElapsed(state.elapsedSeconds),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            Spacer(Modifier.height(40.dp))
            Box(
                modifier = Modifier
                    .size(190.dp)
                    .clip(CircleShape)
                    .background(
                        if (state.talking) {
                            MaterialTheme.colorScheme.tertiary
                        } else {
                            MaterialTheme.colorScheme.primary
                        },
                    )
                    .then(if (connected) Modifier.pointerInput(state.talking) {
                        detectTapGestures(
                            onPress = {
                                onTalkStart()
                                tryAwaitRelease()
                                onTalkEnd()
                            },
                        )
                    } else {
                        Modifier
                    })
                    .testTag("callTalk"),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = stringResource(
                        if (state.talking) R.string.call_talking else R.string.call_hold,
                    ),
                    style = MaterialTheme.typography.titleMedium,
                    color = if (state.talking) {
                        MaterialTheme.colorScheme.onTertiary
                    } else {
                        MaterialTheme.colorScheme.onPrimary
                    },
                    textAlign = TextAlign.Center,
                    modifier = Modifier.padding(16.dp),
                )
            }

            if (state.error != null) {
                Spacer(Modifier.height(20.dp))
                Text(
                    text = state.error,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodyMedium,
                    textAlign = TextAlign.Center,
                )
            }

            Spacer(Modifier.height(40.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterHorizontally),
            ) {
                OutlinedButton(
                    onClick = onToggleMute,
                    enabled = connected,
                ) {
                    Text(
                        stringResource(
                            if (state.muted) R.string.call_unmute else R.string.call_mute,
                        ),
                    )
                }
                Button(
                    onClick = onEnd,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = MaterialTheme.colorScheme.error,
                        contentColor = MaterialTheme.colorScheme.onError,
                    ),
                ) {
                    Text(stringResource(R.string.call_end))
                }
            }
        }
    }
}

@Composable
private fun statusText(state: RoomAudioState): String = when (state.phase) {
    RoomAudioState.Phase.Idle -> stringResource(R.string.call_connecting)
    RoomAudioState.Phase.Connecting -> stringResource(R.string.call_connecting)
    RoomAudioState.Phase.Connected ->
        if (state.muted) {
            stringResource(R.string.call_muted)
        } else {
            stringResource(R.string.call_connected)
        }

    RoomAudioState.Phase.Ended -> stringResource(R.string.call_ended)
    RoomAudioState.Phase.Error -> stringResource(R.string.call_failed)
}

private fun formatElapsed(seconds: Long): String {
    val hours = seconds / 3600
    val minutes = (seconds % 3600) / 60
    val rest = seconds % 60
    return if (hours > 0) {
        String.format(Locale.getDefault(), "%d:%02d:%02d", hours, minutes, rest)
    } else {
        String.format(Locale.getDefault(), "%02d:%02d", minutes, rest)
    }
}
