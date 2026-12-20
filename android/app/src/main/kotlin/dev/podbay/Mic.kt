package dev.podbay

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.SystemClock
import android.util.Log
import kotlin.math.max
import kotlin.math.sqrt

/**
 * The phone's ears. 16 kHz mono PCM goes to the Mac between MIC_START and MIC_END.
 *
 * Tap mode: a tap starts capturing, the next tap sends.
 * Hands-free: while someone can hear (a session listens, `hal ask` is open, or Hal is
 * speaking) the microphone stays live and a voice detector runs here on the phone:
 * your voice starts a capture (and cuts Hal off at once), 1.5 s of silence ends it.
 * Hal's own voice from the speaker is kept out by the platform echo canceller and by
 * raising the threshold with Hal's loudness at the playback head.
 */
class Mic(private val link: Link, private val player: () -> Player?) {
    private val tag = "HalMic"
    private val rate = 16000
    private val frame = 320                       // 20 ms
    @Volatile private var manual = false          // a tap asked to capture
    @Volatile private var stopRequested = false

    init { Thread({ loop() }, "hal-mic").apply { priority = Thread.MAX_PRIORITY }.start() }

    /** Tap: start capturing, or send what was captured. */
    fun tap() {
        if (Hal.listening) stopRequested = true else manual = true
    }

    fun cancel() { if (Hal.listening) stopRequested = true }

    private fun live(): Boolean =
        Hal.connected && Hal.handsFree && (Hal.earsOpen || player()?.speaking == true)

    @SuppressLint("MissingPermission")  // granted by `adb install -g`
    private fun open(): AudioRecord {
        val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        // VOICE_COMMUNICATION engages the platform's echo cancellation path
        val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, rate,
            AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, max(min, rate))
        if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(rec.audioSessionId)?.enabled = true
        if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(rec.audioSessionId)?.enabled = true
        rec.startRecording()
        return rec
    }

    private fun loop() {
        var rec: AudioRecord? = null
        val buf = ByteArray(frame * 2)
        val preroll = ArrayDeque<ByteArray>()         // 300 ms before the voice was detected
        var floor = 0.003f                            // adaptive background level
        var voiced = 0
        var silentMs = 0
        var startedAt = 0L
        var autoEnd = false
        var lastLog = 0L
        while (true) {
            try {
                val want = manual || Hal.listening || live()
                Hal.armed = want && !Hal.listening && live()
                if (!want) {
                    rec?.let { runCatching { it.stop() }; it.release() }
                    rec = null; preroll.clear(); voiced = 0
                    Thread.sleep(50)
                    continue
                }
                val r = rec ?: open().also { rec = it }
                val n = r.read(buf, 0, buf.size)
                if (n <= 0) { Thread.sleep(5); continue }
                val chunk = buf.copyOf(n)
                var sum = 0.0
                for (i in 0 until n / 2) {
                    val s = ((chunk[2 * i + 1].toInt() shl 8) or (chunk[2 * i].toInt() and 0xff)).toShort()
                    sum += s.toDouble() * s
                }
                val rms = (sqrt(sum / (n / 2)) / 32768.0).toFloat()
                Hal.micLevel = if (Hal.listening) rms else 0f

                if (Hal.listening) {
                    link.send(Hal.MIC, chunk)
                    silentMs = if (rms < max(floor * 2.5f, 0.0025f)) silentMs + 20 else 0
                    val tooLong = SystemClock.uptimeMillis() - startedAt > 120_000
                    if (stopRequested || (autoEnd && silentMs >= 1500) || tooLong) {
                        link.send(Hal.MIC_END)
                        Hal.listening = false; Hal.micLevel = 0f
                        manual = false; stopRequested = false; silentMs = 0; voiced = 0
                        preroll.clear()
                    }
                    continue
                }

                if (manual) {  // tap: capture now
                    start(preroll, auto = Hal.handsFree)
                    autoEnd = Hal.handsFree; startedAt = SystemClock.uptimeMillis(); silentMs = 0
                    continue
                }

                // hands-free voice detection, entirely on the phone
                val p = player()
                // the echo canceller leaves ~0 of Hal's voice; a small margin keeps residue out
                val echo = if (p?.speaking == true) p.level() * 0.08f else 0f
                // a real voice through the communication path measured ~0.010-0.02 RMS
                val threshold = max(max(floor * 3.5f, 0.004f), echo)
                if (rms < floor * 2f || floor < 0.001f) floor = floor * 0.97f + rms * 0.03f
                voiced = if (rms > threshold) voiced + 1 else max(0, voiced - 1)
                preroll.addLast(chunk)
                while (preroll.size > 15) preroll.removeFirst()
                val now = SystemClock.uptimeMillis()
                if (now - lastLog > 1000) {
                    lastLog = now
                    Log.d(tag, "rms=%.4f floor=%.4f echo=%.4f thr=%.4f voiced=%d".format(rms, floor, echo, threshold, voiced))
                }
                if (voiced >= 8) {  // ~160 ms of voice
                    Log.i(tag, "voice detected (rms=%.4f thr=%.4f)".format(rms, threshold))
                    if (p?.speaking == true) p.stop()   // barge-in: Hal falls silent here, now
                    start(preroll, auto = true)
                    autoEnd = true; startedAt = now; silentMs = 0
                }
            } catch (e: Exception) {
                Log.w(tag, "mic: $e")
                rec?.let { runCatching { it.release() } }
                rec = null
                Hal.listening = false; manual = false; stopRequested = false
                Thread.sleep(500)
            }
        }
    }

    private fun start(preroll: ArrayDeque<ByteArray>, auto: Boolean) {
        Hal.listening = true
        Hal.touch()
        link.send(Hal.MIC_START)
        for (c in preroll) link.send(Hal.MIC, c)
        preroll.clear()
    }
}
