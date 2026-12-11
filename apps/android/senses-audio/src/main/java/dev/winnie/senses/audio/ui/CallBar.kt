package dev.winnie.senses.audio.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import dev.winnie.senses.audio.R
import dev.winnie.senses.audio.RoomAudioState
import java.util.Locale

/**
 * The call control under the monitor picture: one tap starts a hands-free
 * voice session, the same button ends it.
 *
 * There is no hold gesture.  [RoomAudioSession] gates the microphone by speech
 * so the room hears the owner and not the phone's room playback; this bar only
 * says whether the session is on and how it is doing.
 */
@Composable
fun CallBar(
    state: RoomAudioState,
    active: Boolean,
    enabled: Boolean = true,
    onToggle: () -> Unit,
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Button(
                    onClick = onToggle,
                    enabled = enabled,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = if (active) {
                            MaterialTheme.colorScheme.error
                        } else {
                            MaterialTheme.colorScheme.primary
                        },
                    ),
                    modifier = Modifier.testTag("callToggle"),
                ) {
                    Text(
                        stringResource(if (active) R.string.call_end else R.string.call_start),
                    )
                }
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        text = if (active) {
                            statusText(state)
                        } else {
                            stringResource(R.string.call_idle)
                        },
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    if (active && state.elapsedSeconds > 0) {
                        Text(
                            text = formatElapsed(state.elapsedSeconds),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
            if (active && state.error != null) {
                Text(
                    text = state.error,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(top = 6.dp),
                )
            }
        }
    }
}

@Composable
private fun statusText(state: RoomAudioState): String = when (state.phase) {
    RoomAudioState.Phase.Idle,
    RoomAudioState.Phase.Connecting -> stringResource(R.string.call_connecting)

    RoomAudioState.Phase.Connected ->
        if (state.talking) {
            stringResource(R.string.call_talking)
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
