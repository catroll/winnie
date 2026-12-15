package dev.winnie.app.ui.account

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import dev.winnie.app.R

/**
 * The one-button calendar and contacts sync.
 *
 * It is a card on the account tab rather than a fourth top-level destination:
 * the action is a maintenance step, not something the owner visits to read
 * data, and an extra route would only add a navigation state to keep in sync.
 * The explanation comes before the button because pressing it sends both the
 * WLB calendar and the address book to the host, and that is the one thing the
 * owner must decide knowingly.
 */
@Composable
internal fun CalendarSyncCard(
    state: CalendarSyncUi,
    onSync: () -> Unit,
) {
    SectionCard(title = stringResource(R.string.calendar_sync_title)) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(vertical = 12.dp),
        ) {
            Text(
                text = stringResource(R.string.calendar_sync_body),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(12.dp))
            OutlinedButton(
                onClick = onSync,
                enabled = !state.running,
                modifier = Modifier.testTag("calendarSync"),
            ) {
                if (state.running) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(18.dp),
                        strokeWidth = 2.dp,
                    )
                    Spacer(Modifier.width(8.dp))
                }
                Text(
                    stringResource(
                        if (state.running) {
                            R.string.calendar_sync_running
                        } else {
                            R.string.calendar_sync_now
                        },
                    ),
                )
            }
        }
        if (state.result.isNotBlank()) {
            HorizontalDivider()
            Text(
                text = state.result,
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 12.dp)
                    .testTag("calendarSyncResult"),
            )
        }
    }
}
