package dev.podbay

import android.app.Activity
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioManager
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager

class LensActivity : Activity() {
    companion object { @Volatile var resumed = false }

    private val ticker = Handler(Looper.getMainLooper())
    private val tick = object : Runnable {
        override fun run() { updateScreen(); ticker.postDelayed(this, 1000) }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        } else {
            @Suppress("DEPRECATION")
            window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        }
        volumeControlStream = AudioManager.STREAM_MUSIC
        val lens = LensView(this)
        setContentView(lens)
        hideSystemBars(lens)
        startForegroundService(Intent(this, HalService::class.java))
        takeToken(intent)
    }

    /** Full screen; a swipe from the edge shows the bars for a moment. */
    private fun hideSystemBars(view: View) {
        if (Build.VERSION.SDK_INT >= 30) {
            window.insetsController?.let {
                it.hide(WindowInsets.Type.systemBars())
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            view.systemUiVisibility = View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or View.SYSTEM_UI_FLAG_FULLSCREEN or
                View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_LAYOUT_STABLE
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        takeToken(intent)
    }

    /** `hal pair` passes the pairing token as an extra. */
    private fun takeToken(intent: Intent?) {
        val t = intent?.getStringExtra("token") ?: return
        // same SharedPreferences instance the service reads on every connect attempt
        getSharedPreferences("hal", MODE_PRIVATE).edit().putString("token", t).apply()
    }

    override fun onResume() { super.onResume(); resumed = true; Hal.touch(); ticker.post(tick) }
    override fun onPause() { super.onPause(); resumed = false; ticker.removeCallbacks(tick) }

    /**
     * Screen stays on while connected and charging; on battery only for 60 s after the last
     * speech or touch. With the daemon gone the screen may sleep.
     */
    private fun updateScreen() {
        val battery = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val charging = (battery?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0
        val busy = Hal.listening || Hal.remoteState == "thinking" || Hal.remoteState == "awaiting"
        val recent = SystemClock.uptimeMillis() - Hal.lastActivity < 60_000
        val on = Hal.connected && (charging || busy || recent)
        if (on) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }
}
