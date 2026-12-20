package dev.podbay

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.os.PowerManager
import java.util.concurrent.LinkedBlockingQueue
import kotlin.math.sqrt

/**
 * Streams Hal's 24 kHz mono speech. Loudness is computed per 20 ms block of the samples
 * written and looked up at the playback head, so the lens moves with what you hear.
 * Each sentence's frame span is recorded when it is queued, so the caption can scroll
 * with the voice; utterance ends are frame positions checked against the head too.
 */
class Player(private val power: PowerManager, private val onPlayed: (Int) -> Unit) {
    companion object { const val TAIL = 24000 * 2 * 3 / 10 }   // 300 ms of silence after each utterance
    private val rate = 24000
    private val block = 480                       // 20 ms
    private val rms = FloatArray(1 shl 15)        // ring of block loudness, ~11 min
    private val queue = LinkedBlockingQueue<Cmd>()
    private val lock = Any()
    @Volatile private var track = newTrack()
    @Volatile private var generation = 0
    @Volatile private var written = 0L            // frames written to the current track
    @Volatile private var enqueued = 0L           // frames queued for the current track
    private val segs = ArrayList<Seg>()           // sentences with their frame spans
    private val ends = ArrayList<Pair<Long, Int>>()
    @Volatile var subtitleUntil = 0L; private set

    /** A sentence and its frames on the current track; end is -1 until the next one starts. */
    class Seg(val start: Long, var end: Long, val text: String)
    class Caption(val segs: List<Seg>, val head: Long)

    private sealed class Cmd {
        object Begin : Cmd()
        class Pcm(val data: ByteArray) : Cmd()
        class End(val id: Int) : Cmd()
        object Reset : Cmd()
    }

    init {
        Thread({ writer() }, "hal-player").apply { priority = Thread.MAX_PRIORITY }.start()
        Thread({ monitor() }, "hal-player-monitor").start()
    }

    fun begin() = queue.put(Cmd.Begin)

    fun mark(text: String) = synchronized(lock) {
        synchronized(segs) {
            if (!speaking) segs.removeAll { it.end in 0..head() }   // a new utterance after silence
            closeLast()
            segs.add(Seg(enqueued, -1, text))
            while (segs.size > 16) segs.removeAt(0)
        }
    }

    fun pcm(data: ByteArray) = synchronized(lock) {
        enqueued += data.size / 2
        queue.put(Cmd.Pcm(data))
    }

    fun end(id: Int) = synchronized(lock) {
        synchronized(segs) { closeLast() }
        enqueued += TAIL / 2
        queue.put(Cmd.End(id))
    }

    private fun closeLast() { segs.lastOrNull()?.let { if (it.end < 0) it.end = enqueued } }

    fun caption(): Caption = synchronized(segs) {
        Caption(segs.map { Seg(it.start, it.end, it.text) }, head())
    }

    /** Silence now and forget everything queued. */
    fun stop() {
        synchronized(lock) {
            generation++
            queue.clear()
            runCatching { track.pause(); track.flush() }
            enqueued = 0
            synchronized(segs) { segs.clear() }
            queue.put(Cmd.Reset)
        }
    }

    val speaking: Boolean get() = head() < written && written > 0

    fun level(): Float {
        val h = head()
        return if (h < written) rms[((h / block) % rms.size).toInt()] else 0f
    }

    // other threads may race a Reset; a released track just reads as position 0
    private fun head(): Long =
        try { track.playbackHeadPosition.toLong() and 0xffffffffL } catch (e: IllegalStateException) { 0L }

    private fun newTrack(): AudioTrack {
        val min = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
        return AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder()
                .setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(maxOf(min, rate * 2 / 5))
            .build().also { it.play() }
    }

    private fun writer() {
        while (true) {
            val cmd = queue.take()
            val gen = generation
            when (cmd) {
                is Cmd.Reset -> synchronized(lock) {
                    val old = track
                    written = 0
                    track = newTrack()   // swap first, so readers never see a released track
                    runCatching { old.release() }
                    synchronized(segs) { ends.clear() }
                }
                is Cmd.Begin -> if (!power.isInteractive) Thread.sleep(400)  // let the screen come on
                is Cmd.Pcm -> write(cmd.data, gen)
                is Cmd.End -> {
                    write(ByteArray(TAIL), gen)   // the tail pushes the last words out
                    synchronized(segs) { ends.add(written to cmd.id) }
                }
            }
        }
    }

    private fun write(data: ByteArray, gen: Int) {
        // loudness per absolute 20 ms block
        val frames = data.size / 2
        var i = 0
        while (i < frames) {
            val frame = written + i
            val n = minOf(block - (frame % block).toInt(), frames - i)
            var sum = 0.0
            for (k in 0 until n) {
                val s = ((data[2 * (i + k) + 1].toInt() shl 8) or (data[2 * (i + k)].toInt() and 0xff)).toShort()
                sum += s.toDouble() * s
            }
            rms[((frame / block) % rms.size).toInt()] = (sqrt(sum / n) / 32768.0).toFloat()
            i += n
        }
        var off = 0
        while (off < data.size) {
            if (generation != gen) return
            val w = track.write(data, off, data.size - off, AudioTrack.WRITE_NON_BLOCKING)
            if (w < 0) return
            off += w
            written += w / 2
            if (w == 0) Thread.sleep(10)
        }
    }

    private fun monitor() {
        while (true) {
            Thread.sleep(20)
            val h = head()
            val played = ArrayList<Int>()
            synchronized(segs) {
                while (ends.isNotEmpty() && ends[0].first <= h) played.add(ends.removeAt(0).second)
            }
            if (h < written) {
                Hal.touch()
                subtitleUntil = android.os.SystemClock.uptimeMillis() + 5000  // linger after the last word
            }
            played.forEach(onPlayed)
        }
    }
}
