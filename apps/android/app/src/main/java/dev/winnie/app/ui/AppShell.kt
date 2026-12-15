package dev.winnie.app.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.annotation.DrawableRes
import androidx.annotation.StringRes
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import dev.winnie.app.AppContainer
import dev.winnie.app.R
import dev.winnie.app.audio.AndroidSpeaker
import dev.winnie.app.audio.WakeWordController
import dev.winnie.app.data.Session
import dev.winnie.app.ui.account.AccountScreen
import dev.winnie.app.ui.account.AccountViewModel
import dev.winnie.app.ui.account.CalendarSyncViewModel
import dev.winnie.app.ui.chat.ChatHistoryScreen
import dev.winnie.app.ui.camera.CameraScreen
import dev.winnie.app.ui.chat.ChatScreen
import dev.winnie.app.ui.chat.ChatViewModel
import dev.winnie.app.ui.chat.VoiceState
import dev.winnie.app.ui.home.HomeScreen
import dev.winnie.app.ui.meeting.MeetingScreen
import dev.winnie.app.ui.phone.PhoneDataScreen
import dev.winnie.app.ui.push.PushSettingsScreen
import dev.winnie.app.ui.record.RecordScreen

/**
 * The four top-level destinations. Everything else is a detail screen opened on
 * top of them. Four text actions used to share the app bar with the title, which
 * is what squeezed "Winnie" onto two lines; each destination now owns a tab.
 */
enum class SignedInTab(@StringRes val labelRes: Int, @DrawableRes val icon: Int) {
    Chat(R.string.tab_chat, R.drawable.ic_chat),
    Meetings(R.string.tab_meetings, R.drawable.ic_meetings),
    Phone(R.string.tab_phone, R.drawable.ic_phone_data),
    Camera(R.string.tab_camera, R.drawable.ic_camera),
    Account(R.string.tab_account, R.drawable.ic_account),
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SignedInFlow(
    container: AppContainer,
    session: Session,
    onSignOut: () -> Unit,
) {
    var tab by rememberSaveable { mutableStateOf(SignedInTab.Chat) }
    var openMeetingId by rememberSaveable { mutableStateOf<String?>(null) }
    var showRecorder by rememberSaveable { mutableStateOf(false) }
    var showAlerts by rememberSaveable { mutableStateOf(false) }
    var showHistory by rememberSaveable { mutableStateOf(false) }
    var wakeEnabled by remember { mutableStateOf(container.wakePrefs.enabled) }
    var voiceOutput by remember { mutableStateOf(container.settings.voiceOutput) }
    val appContext = LocalContext.current.applicationContext

    // A conversation must not be shared with another account on the same
    // phone, so the view models are keyed by the signed-in user.
    val chatViewModel: ChatViewModel = viewModel(
        key = "chat:" + session.user.id,
        factory = viewModelFactory {
            initializer {
                ChatViewModel(
                    sessions = container.sessions,
                    settings = container.settings,
                    newRecorder = container::newRecorder,
                    speaker = AndroidSpeaker(appContext, container.settings),
                )
            }
        },
    )
    val chatUi by chatViewModel.ui.collectAsStateWithLifecycle()

    val accountViewModel: AccountViewModel = viewModel(
        key = "account:" + session.user.id,
        factory = viewModelFactory {
            initializer { AccountViewModel(container.credentials) }
        },
    )
    val accountUi by accountViewModel.ui.collectAsStateWithLifecycle()

    // The on-demand sync is keyed like the other view models so its report does
    // not survive a switch to another account on the same phone.
    val calendarSyncViewModel: CalendarSyncViewModel = viewModel(
        key = "calendar-sync:" + session.user.id,
        factory = viewModelFactory {
            initializer { CalendarSyncViewModel(container) }
        },
    )
    val calendarSyncUi by calendarSyncViewModel.ui.collectAsStateWithLifecycle()
    val voiceRequest by container.voiceRequests.collectAsStateWithLifecycle()

    // Opening the app is the one moment Android allows this service to start,
    // so a listening owner gets it back after a reboot or a process death.
    LaunchedEffect(session.user.id) {
        WakeWordController.start(appContext)
    }

    val recordPermission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        wakeEnabled = granted
        if (granted) WakeWordController.setEnabled(appContext, true)
    }

    // A wake opens the chat and starts the turn. The request is consumed before
    // it is used so a recomposition cannot start a second recording.
    LaunchedEffect(voiceRequest?.id) {
        val request = voiceRequest ?: return@LaunchedEffect
        container.consumeVoiceTurn()
        tab = SignedInTab.Chat
        openMeetingId = null
        showRecorder = false
        showHistory = false
        showAlerts = false
        chatViewModel.startVoiceTurn(request.preRoll)
    }

    // Only a turn that has finished gives the microphone back to the service.
    // Resuming on the initial Idle would race the recording that is about to
    // start, and the two recorders would leave one of them with silence.
    var previousVoice by remember { mutableStateOf<VoiceState>(VoiceState.Idle) }
    LaunchedEffect(chatUi.voice) {
        val previous = previousVoice
        previousVoice = chatUi.voice
        if (
            previous != VoiceState.Idle &&
            chatUi.voice == VoiceState.Idle &&
            !chatUi.speaking
        ) {
            WakeWordController.resume(appContext)
        }
    }

    // A spoken reply goes out of the loudspeaker and back into the microphone,
    // which is the one thing the wake detector must not hear: the answer can
    // contain the wake word, and then the phone answers itself. The microphone
    // is given back when the reply has been read.
    //
    // `pausedForSpeech` is what makes this a hand-over rather than a reflex: a
    // resume on the first composition (speaking starts false) would start the
    // service behind the owner's back, and a resume while a turn is recording
    // would take the microphone from the recorder — the two-captures-one-winner
    // rule again. The voice state's own effect is the fallback that gives
    // listening back if a turn was already running here.
    var pausedForSpeech by remember { mutableStateOf(false) }
    LaunchedEffect(chatUi.speaking) {
        if (chatUi.speaking) {
            pausedForSpeech = true
            WakeWordController.pause(appContext)
        } else if (pausedForSpeech) {
            pausedForSpeech = false
            if (chatUi.voice == VoiceState.Idle) {
                WakeWordController.resume(appContext)
            }
        }
    }

    // Entering the account tab is where the saved-password state is shown; read
    // it again instead of trusting what it was when the shell first composed.
    LaunchedEffect(tab) {
        if (tab == SignedInTab.Account) {
            accountViewModel.refresh()
            // The service switches this off when the permission is gone or the
            // engine failed to load; re-read it instead of trusting the switch.
            wakeEnabled = container.wakePrefs.enabled
        }
    }

    BackHandler(
        enabled = showAlerts || showHistory || showRecorder ||
            openMeetingId != null || tab != SignedInTab.Chat,
    ) {
        when {
            showAlerts -> showAlerts = false
            showHistory -> showHistory = false
            showRecorder -> showRecorder = false
            openMeetingId != null -> openMeetingId = null
            else -> tab = SignedInTab.Chat
        }
    }

    when {
        showAlerts -> PushSettingsScreen(
            container = container,
            onBack = { showAlerts = false },
        )

        showRecorder -> RecordScreen(
            container = container,
            onClose = { showRecorder = false },
            onFinished = { createdId ->
                showRecorder = false
                openMeetingId = createdId
            },
        )

        openMeetingId != null -> MeetingScreen(
            container = container,
            meetingId = openMeetingId.orEmpty(),
            onBack = { openMeetingId = null },
        )

        showHistory -> ChatHistoryScreen(
            ui = chatUi,
            onOpen = { conversationId ->
                showHistory = false
                tab = SignedInTab.Chat
                chatViewModel.openConversation(conversationId)
            },
            onNewChat = {
                showHistory = false
                tab = SignedInTab.Chat
                chatViewModel.newChat()
            },
            onRefresh = chatViewModel::loadHistory,
            onBack = { showHistory = false },
        )

        else -> {
            val navBar: @Composable () -> Unit = {
                WinnieNavBar(current = tab, onSelect = { tab = it })
            }
            when (tab) {
                SignedInTab.Chat -> ChatScreen(
                    ui = chatUi,
                    onInputChange = chatViewModel::onInputChange,
                    onSend = chatViewModel::send,
                    onNewChat = chatViewModel::newChat,
                    onOpenHistory = {
                        showHistory = true
                        chatViewModel.loadHistory()
                    },
                    onDismissError = chatViewModel::dismissError,
                    onStartVoice = { chatViewModel.startVoiceTurn() },
                    onCancelVoice = chatViewModel::cancelVoiceTurn,
                    onDismissVoiceFailure = chatViewModel::dismissVoiceFailure,
                    onSpeak = chatViewModel::speak,
                    // With the keyboard open the navigation bar would sit
                    // between the composer and the cursor; hide it while typing.
                    bottomBar = { if (!WindowInsets.isImeVisible) navBar() },
                )

                SignedInTab.Meetings -> HomeScreen(
                    container = container,
                    onOpenMeeting = { openMeetingId = it },
                    onRecord = { showRecorder = true },
                    bottomBar = navBar,
                )

                SignedInTab.Phone -> PhoneDataScreen(
                    container = container,
                    bottomBar = navBar,
                )

                SignedInTab.Camera -> CameraScreen(
                    container = container,
                    bottomBar = navBar,
                )

                SignedInTab.Account -> AccountScreen(
                    user = session.user,
                    serverUrl = session.serverUrl,
                    savedPassword = accountUi.savedPassword,
                    onForgetPassword = accountViewModel::forgetSavedPassword,
                    onOpenAlerts = { showAlerts = true },
                    wakeEnabled = wakeEnabled,
                    onWakeChange = { enabled ->
                        if (!enabled) {
                            wakeEnabled = false
                            WakeWordController.setEnabled(appContext, false)
                        } else if (
                            ContextCompat.checkSelfPermission(
                                appContext,
                                Manifest.permission.RECORD_AUDIO,
                            ) == PackageManager.PERMISSION_GRANTED
                        ) {
                            wakeEnabled = true
                            WakeWordController.setEnabled(appContext, true)
                        } else {
                            // The microphone permission is requested from a
                            // visible screen, which is also the only state in
                            // which the service may start.
                            recordPermission.launch(Manifest.permission.RECORD_AUDIO)
                        }
                    },
                    voiceOutput = voiceOutput,
                    onVoiceOutputChange = { next ->
                        voiceOutput = next
                        container.settings.voiceOutput = next
                        // Turning reading off is also the way to silence a reply
                        // that is being read right now.
                        if (!next.enabled) chatViewModel.stopSpeaking()
                    },
                    onPreviewVoice = chatViewModel::previewVoice,
                    calendarSync = calendarSyncUi,
                    onCalendarSync = calendarSyncViewModel::syncNow,
                    onSignOut = onSignOut,
                    bottomBar = navBar,
                )
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun WinnieNavBar(
    current: SignedInTab,
    onSelect: (SignedInTab) -> Unit,
) {
    NavigationBar {
        SignedInTab.entries.forEach { destination ->
            NavigationBarItem(
                selected = destination == current,
                onClick = { onSelect(destination) },
                icon = {
                    Icon(
                        painter = painterResource(destination.icon),
                        contentDescription = null,
                    )
                },
                label = { Text(stringResource(destination.labelRes)) },
            )
        }
    }
}
