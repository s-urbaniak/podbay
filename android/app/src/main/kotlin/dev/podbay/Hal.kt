package dev.podbay

/** Shared state between the service (network, audio) and the lens (drawing). */
object Hal {
    const val PORT = 7979

    // Mac -> phone
    const val WAKE = 1; const val UTT_START = 2; const val SENTENCE = 3; const val PCM = 4
    const val UTT_END = 5; const val FLOOR = 6; const val STATE = 7; const val STOP = 8
    const val USER_TEXT = 9; const val HELLO_OK = 10; const val EARS = 11
    // phone -> Mac
    const val HELLO = 64; const val PLAYED = 65; const val TAP_STOP = 66; const val MIC_START = 67
    const val MIC = 68; const val MIC_END = 69; const val PING = 70

    @Volatile var paired = false
    @Volatile var connected = false
    @Volatile var via = ""                 // "usb" or "wifi"
    @Volatile var remoteState = "gone"     // idle | thinking | awaiting | gone
    @Volatile var floor: String? = null    // session that receives what you say
    @Volatile var userText: String? = null
    @Volatile var userTextTo: String? = null
    @Volatile var userTextAt = 0L
    @Volatile var listening = false        // capturing your words right now (ring bright)
    @Volatile var handsFree = false        // long press: Hal hears you start speaking by itself
    @Volatile var earsOpen = false         // the daemon has someone who wants to hear you
    @Volatile var armed = false            // hands-free microphone live, waiting for your voice
    @Volatile var micLevel = 0f
    @Volatile var subtitlesOn = true
    @Volatile var lastActivity = 0L        // uptime ms of the last speech, touch or connect

    @Volatile var service: HalService? = null

    fun touch() { lastActivity = android.os.SystemClock.uptimeMillis() }
}
