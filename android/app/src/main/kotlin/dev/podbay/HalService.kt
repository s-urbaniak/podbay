package dev.podbay

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import org.json.JSONObject

/** Keeps the link, player and microphone alive while the screen is off. */
class HalService : Service() {
    lateinit var player: Player
    private lateinit var link: Link
    private lateinit var mic: Mic
    private lateinit var power: PowerManager

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        power = getSystemService(PowerManager::class.java)
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("hal", "Hal", NotificationManager.IMPORTANCE_LOW))
        val n = Notification.Builder(this, "hal")
            .setSmallIcon(R.drawable.ic_hal)
            .setContentTitle("Hal is watching")
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 29) startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        else startForeground(1, n)

        player = Player(power) { id -> link.sendJson(Hal.PLAYED, JSONObject().put("id", id)) }
        link = Link(this, ::token, ::onFrame) { up ->
            if (up) Hal.touch() else {
                player.stop()
                mic.cancel()
                Hal.remoteState = "gone"
                Hal.earsOpen = false
            }
        }
        mic = Mic(link) { if (::player.isInitialized) player else null }
        Hal.subtitlesOn = prefs().getBoolean("subtitles", true)
        Hal.handsFree = prefs().getBoolean("handsFree", false)
        Hal.service = this
        link.start()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int) = START_STICKY

    override fun onDestroy() {
        link.stop()
        Hal.service = null
        super.onDestroy()
    }

    private fun prefs() = getSharedPreferences("hal", Context.MODE_PRIVATE)
    private fun token() = prefs().getString("token", "") ?: ""

    fun toggleSubtitles() {
        Hal.subtitlesOn = !Hal.subtitlesOn
        prefs().edit().putBoolean("subtitles", Hal.subtitlesOn).apply()
    }

    fun toggleHandsFree() {
        Hal.handsFree = !Hal.handsFree
        prefs().edit().putBoolean("handsFree", Hal.handsFree).apply()
    }

    /**
     * Tap: start listening, or send what was said. Tapping while Hal speaks silences him
     * here at once; MIC_START tells the daemon, which then drops the rest of the speech.
     */
    fun tap() {
        if (!Hal.connected) return
        if (!Hal.listening && player.speaking) player.stop()
        mic.tap()
    }

    private fun onFrame(type: Int, payload: ByteArray) {
        fun json() = JSONObject(String(payload))
        when (type) {
            Hal.WAKE -> wake()
            Hal.UTT_START -> { Hal.remoteState = "idle"; player.begin() }
            Hal.SENTENCE -> player.mark(json().getString("text"))
            Hal.PCM -> player.pcm(payload)
            Hal.UTT_END -> player.end(json().getInt("id"))
            Hal.STOP -> player.stop()
            Hal.FLOOR -> Hal.floor = json().optString("session").ifEmpty { null }
            Hal.STATE -> Hal.remoteState = json().getString("state")
            Hal.EARS -> Hal.earsOpen = json().getBoolean("open")
            Hal.USER_TEXT -> json().let {
                Hal.userText = it.getString("text")
                Hal.userTextTo = if (it.isNull("to")) null else it.getString("to")
                Hal.userTextAt = android.os.SystemClock.uptimeMillis()
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun wake() {
        Hal.touch()
        if (!power.isInteractive) {
            power.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP, "hal:wake")
                .acquire(5000)
        }
        if (!LensActivity.resumed) {
            startActivity(Intent(this, LensActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT))
        }
    }
}
