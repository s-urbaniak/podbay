package dev.podbay

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.os.Build
import android.os.SystemClock
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.view.GestureDetector
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import kotlin.math.PI
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * The lens, after Simon Lepel's "HAL 9000 in pure CSS/LESS" (github.com/simbo/HAL9000, GPLv2;
 * see THIRD_PARTY_NOTICES.md), by way of the HalLensPainter of an earlier Flutter prototype,
 * plus a "life" factor (a dead black eye when the daemon is gone) and the subtitles.
 * Tap to talk, tap again to send (a tap while Hal speaks silences him and listens);
 * long press toggles hands-free; double-tap toggles subtitles. A ring of light around
 * the eye means the microphone is open.
 */
@SuppressLint("ViewConstructor", "ClickableViewAccessibility")
class LensView(ctx: Context) : View(ctx) {
    private val dp = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private var level = 0f      // smoothed loudness
    private var life = 0f       // 0 dead eye .. 1 awake
    private var heat = 0f       // amber glow while processing
    private val start = SystemClock.uptimeMillis()

    private val userPaint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(0x9A, 0x8F, 0x8F); textSize = 16 * dp
        typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)
    }
    private val labelPaint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(0x6A, 0x24, 0x20); textSize = 12 * dp; textAlign = Paint.Align.CENTER
        typeface = Typeface.MONOSPACE
    }

    private val gestures = GestureDetector(ctx, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDown(e: MotionEvent) = true
        override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
            Hal.touch()
            if (Hal.connected) performHapticFeedback(if (Build.VERSION.SDK_INT >= 30) HapticFeedbackConstants.CONFIRM else HapticFeedbackConstants.VIRTUAL_KEY)
            Hal.service?.tap()
            return true
        }
        override fun onDoubleTap(e: MotionEvent): Boolean { Hal.touch(); Hal.service?.toggleSubtitles(); return true }
        override fun onLongPress(e: MotionEvent) {
            Hal.touch()
            performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            Hal.service?.toggleHandsFree()
        }
    })

    init { setBackgroundColor(Color.BLACK) }

    override fun onTouchEvent(e: MotionEvent): Boolean = gestures.onTouchEvent(e)

    override fun onDraw(canvas: Canvas) {
        val now = SystemClock.uptimeMillis()
        val t = (now - start) / 1000.0
        val player = Hal.service?.player

        // inputs -> intensity
        val audio = if (Hal.listening) Hal.micLevel * 0.8f else player?.level() ?: 0f
        level = max(audio, level * 0.86f)
        life += ((if (Hal.connected) 1f else 0f) - life) * 0.04f
        val boosted = min(level * 2.6f, 1f)
        val breathe = cssPulse(((t / 8.0) % 1.0).toFloat())
        val state = Hal.remoteState
        val thinking = Hal.connected && !Hal.listening && state == "thinking"
        val pulse = 0.5f + 0.5f * sin(t * 2 * PI / 1.65).toFloat()
        val targetHeat = if (thinking) 0.78f + 0.22f * pulse else 0f
        heat += (targetHeat - heat) * 0.12f
        val extra = when (state) {
            "thinking" -> heat * 0.68f
            "awaiting" -> 0.22f + 0.10f * sin(t * 2 * PI / 2.4).toFloat()
            else -> 0f
        }
        val intensity = ((breathe * 0.26f * 0.7f + boosted * 1.10f + extra).coerceIn(0f, 1f)) * life

        val size = min(width.toFloat(), height * 0.62f) * 0.86f
        val cx = width / 2f
        val cy = height * 0.38f
        drawRing(canvas, cx, cy, size / 2f, now)
        drawLens(canvas, cx, cy, size / 2f, intensity)
        drawText(canvas, cy + size / 2f + 28 * dp, now, player)
        postInvalidateOnAnimation()
    }

    private var ring = 0f   // smoothed ring brightness

    /**
     * The ring: bright and moving with your voice while capturing, a steady dim glow while
     * hands-free is armed, a faint trace when hands-free is on but nobody is listening.
     */
    private fun drawRing(c: Canvas, cx: Float, cy: Float, r: Float, now: Long) {
        val target = when {
            Hal.listening -> 0.75f + min(Hal.micLevel * 6f, 0.25f)
            Hal.armed -> 0.32f + 0.06f * sin(now / 900.0).toFloat()
            Hal.handsFree && Hal.connected -> 0.08f
            else -> 0f
        }
        ring += (target - ring) * 0.15f
        if (ring < 0.01f) return
        paint.style = Paint.Style.STROKE
        for (k in 0 until 6) {   // soft glow: widening, fading strokes
            paint.strokeWidth = (3 + k * 5) * dp
            paint.color = a(0xFFFF5A36.toInt(), ring * (0.55f - k * 0.085f))
            c.drawCircle(cx, cy, r * 1.035f, paint)
        }
        paint.style = Paint.Style.FILL
    }

    private fun radial(cx: Float, cy: Float, r: Float, colors: IntArray, stops: FloatArray) =
        RadialGradient(cx, cy, max(r, 0.01f), colors, stops, Shader.TileMode.CLAMP)

    private fun a(color: Int, alpha: Float) =
        Color.argb((alpha.coerceIn(0f, 1f) * 255).toInt(), Color.red(color), Color.green(color), Color.blue(color))

    private fun circle(c: Canvas, cx: Float, cy: Float, r: Float, shader: Shader?, color: Int = Color.BLACK) {
        paint.shader = shader; paint.color = color; paint.style = Paint.Style.FILL
        c.drawCircle(cx, cy, r, paint)
        paint.shader = null
    }

    /** One soft white ellipse centred at (0, y): a faint halo, then the body. */
    private fun reflection(c: Canvas, y: Float, w: Float, h: Float, alpha: Float, r: Float) {
        val soft = r * 0.012f
        paint.color = a(Color.WHITE, alpha * 0.45f)
        c.drawOval(RectF(-w / 2 - soft, y - h / 2 - soft, w / 2 + soft, y + h / 2 + soft), paint)
        paint.color = a(Color.WHITE, alpha)
        c.drawOval(RectF(-w / 2, y - h / 2, w / 2, y + h / 2), paint)
    }

    private fun drawLens(c: Canvas, cx: Float, cy: Float, r: Float, i: Float) {
        val top = cy - r; val bottom = cy + r
        circle(c, cx, cy, r, radial(cx, cy, r, intArrayOf(0xFF3A3232.toInt(), 0xFF090000.toInt(), Color.BLACK),
            floatArrayOf(0f, 0.62f, 1f)))
        circle(c, cx, cy, r * 0.98f, LinearGradient(cx, top, cx, bottom,
            intArrayOf(0xFFC5ACAC.toInt(), 0xFFB1A8A8.toInt(), 0xFF564D4D.toInt(), 0xFF3F3535.toInt()),
            floatArrayOf(0f, 0.34f, 0.5f, 1f), Shader.TileMode.CLAMP))
        circle(c, cx, cy, r * 0.945f, LinearGradient(cx, top, cx, bottom,
            intArrayOf(0xFF644A4A.toInt(), 0xFF6A5151.toInt(), 0xFFBCA9A9.toInt(), 0xFFCBBABA.toInt()),
            floatArrayOf(0f, 0.44f, 0.53f, 1f), Shader.TileMode.CLAMP))
        val cav = r * 0.91f
        circle(c, cx, cy, cav, null, Color.BLACK)

        // the base glow fades out completely for the dead eye
        val g = 0.04f + 0.96f * life
        circle(c, cx, cy, cav, radial(cx, cy, cav,
            intArrayOf(a(0xFFFFF063.toInt(), g), a(0xFFFA0C02.toInt(), g), a(0xFFC80901.toInt(), g),
                a(0xFF310200.toInt(), g), Color.BLACK),
            floatArrayOf(0.02f, 0.10f, 0.30f, 0.55f, 0.85f)))
        circle(c, cx, cy, cav, radial(cx, cy, cav * (1f + i * 0.12f),
            intArrayOf(a(0xFFFFF063.toInt(), (0.06f + i * 0.10f) * life), a(0xFFFA0C02.toInt(), (0.16f + i * 0.28f) * life),
                a(0xFFC80901.toInt(), (0.24f + i * 0.36f) * life), a(0xFF0C0000.toInt(), 0.36f + i * 0.18f),
                Color.TRANSPARENT),
            floatArrayOf(0.05f, 0.15f, 0.40f, 0.65f, 0.85f)))

        // bloom (a soft radial instead of a blur mask filter)
        val bloomR = r * (0.22f + i * 0.16f)
        val blur = 46 * dp
        val bloom = a(0xFFEF3B08.toInt(), (0.12f + i * 0.32f) * life)
        circle(c, cx, cy, bloomR + blur, radial(cx, cy, bloomR + blur,
            intArrayOf(bloom, bloom, Color.TRANSPARENT), floatArrayOf(0f, bloomR / (bloomR + blur) * 0.7f, 1f)))

        val blendR = r * (0.15f + i * 0.08f)
        circle(c, cx, cy, r * (0.16f + i * 0.08f), radial(cx, cy, blendR,
            intArrayOf(a(0xFFFFD97A.toInt(), (0.08f + i * 0.06f) * life), a(0xFFFF6C28.toInt(), (0.32f + i * 0.12f) * life),
                a(0xFFDD290B.toInt(), (0.26f + i * 0.10f) * life), Color.TRANSPARENT),
            floatArrayOf(0f, 0.24f, 0.58f, 1f)))

        // Spread the orange glow under the glass, leaving a deep red outer edge.
        // Driven by state so the lens stays bright even with the hum disabled.
        if (heat > 0.01f) {
            val glowR = cav * (0.45f + heat * 0.30f)
            val strength = heat * life
            circle(c, cx, cy, glowR, radial(cx, cy, glowR,
                intArrayOf(a(0xFFFFF19A.toInt(), strength), a(0xFFFFAD26.toInt(), strength),
                    a(0xFFFF7606.toInt(), strength), a(0xFFFF4800.toInt(), strength * 0.72f),
                    0x00FF3000),
                floatArrayOf(0f, 0.17f, 0.43f, 0.67f, 1f)))
        }

        val hotR = r * (0.060f + i * 0.060f + heat * 0.024f)
        circle(c, cx, cy, hotR, radial(cx, cy, hotR,
            intArrayOf(a(0xFFFFF7B8.toInt(), life), a(0xFFFFC964.toInt(), life), a(0xFFFF6524.toInt(), life),
                a(0xFFDA2608.toInt(), 0.44f * life), Color.TRANSPARENT),
            floatArrayOf(0f, 0.18f, 0.42f, 0.74f, 1f)))

        // glass reflections: three ellipses on a line from the upper left towards the centre,
        // with the proportions of the CSS original (a 0.48r x 0.16r ellipse centred at
        // (-0.44r, -0.44r), turned 45 degrees; two smaller ones follow along its short axis)
        c.save()
        c.translate(cx - r * 0.44f, cy - r * 0.44f)
        c.rotate(-45f)
        val w = r * 0.48f; val h = r * 0.16f
        reflection(c, 0f, w, h, 0.12f + i * 0.04f, r)
        reflection(c, h * 1.05f, w * 0.50f, h * 0.50f, 0.10f + i * 0.03f, r)
        reflection(c, h * 2.13f, w * 0.26f, h * 0.26f, 0.10f + i * 0.03f, r)
        c.restore()

        paint.style = Paint.Style.STROKE; paint.strokeWidth = r * 0.012f; paint.color = 0x33000000
        c.drawCircle(cx, cy, r * 0.98f, paint)
        paint.style = Paint.Style.FILL
    }

    private fun drawText(c: Canvas, y0: Float, now: Long, player: Player?) {
        val margin = 28 * dp
        val w = (width - 2 * margin).toInt()
        val infoTop = height - 112 * dp
        if (Hal.subtitlesOn && player != null) drawCaption(c, y0, infoTop - 8 * dp, now, player, margin)

        // small status lines between the caption and the bottom label
        var y = infoTop
        fun line(text: String, alpha: Float) {
            val saved = userPaint.alpha
            userPaint.alpha = (alpha.coerceIn(0f, 1f) * 255).toInt()
            val layout = StaticLayout.Builder.obtain(text, 0, text.length, userPaint, w)
                .setAlignment(Layout.Alignment.ALIGN_CENTER).setMaxLines(2)
                .setEllipsize(android.text.TextUtils.TruncateAt.START).build()
            c.save(); c.translate(margin, y); layout.draw(c); c.restore()
            y += layout.height + 6 * dp
            userPaint.alpha = saved
        }
        when {
            !Hal.paired -> line("not paired: run `hal pair` on the Mac", 0.8f)
            Hal.listening && Hal.handsFree -> line("listening… pause or tap when you are done", 0.9f)
            Hal.listening -> line("listening… tap when you are done", 0.9f)
            Hal.remoteState == "awaiting" && player?.speaking != true -> line("Hal awaits your answer. Tap to speak.", 0.6f)
            else -> {
                val ut = Hal.userText
                val age = now - Hal.userTextAt
                if (Hal.subtitlesOn && ut != null && age < 8000) {
                    val to = Hal.userTextTo?.let { "  → $it" } ?: "  (nobody is listening)"
                    line("“$ut”$to", min(1f, (8000 - age) / 1500f) * 0.8f)
                }
            }
        }
        // who receives what you say, faint at the bottom
        val label = when {
            !Hal.connected && Hal.paired -> "Hal is asleep"
            Hal.connected -> listOfNotNull(Hal.floor?.let { "→ $it" }, Hal.via).joinToString("  ·  ")
            else -> ""
        }
        if (label.isNotEmpty()) c.drawText(label, width / 2f, height - 24 * dp, labelPaint)
    }

    // ---------------------------------------------------------------- caption

    private val captionPaint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = 22 * dp; letterSpacing = 0.07f
        typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)
    }
    private var capText = ""
    private var capWidth = 0
    private var capLayout: StaticLayout? = null
    private var capStarts = IntArray(0)
    private var capScroll = Float.NaN

    /**
     * Hal's words drift upward through a window under the lens, in step with his voice:
     * the spoken line glows at a fixed reading line, what was said fades to dim red
     * above, what is coming waits pale below, and both edges dissolve into black.
     */
    private fun drawCaption(c: Canvas, top: Float, bottom: Float, now: Long, player: Player, margin: Float) {
        val cap = player.caption()
        val fade = min(1f, (player.subtitleUntil - now) / 1500f)
        if (cap.segs.isEmpty() || fade <= 0f || bottom - top < 40 * dp) { capScroll = Float.NaN; return }
        val w = (width - 2 * margin).toInt()
        val text = cap.segs.joinToString("  ") { it.text }
        if (text != capText || w != capWidth) {
            capText = text; capWidth = w
            capLayout = StaticLayout.Builder.obtain(text, 0, text.length, captionPaint, w)
                .setAlignment(Layout.Alignment.ALIGN_CENTER).setLineSpacing(0f, 1.18f).build()
            var off = 0
            capStarts = IntArray(cap.segs.size) { i -> off.also { off += cap.segs[i].text.length + 2 } }
        }
        val layout = capLayout ?: return

        // where in the text the voice is now: the sentence under the head, interpolated by time
        val h = cap.head
        val i = cap.segs.indexOfLast { it.start <= h }.coerceAtLeast(0)
        val seg = cap.segs[i]
        val len = seg.text.length
        val end = if (seg.end > seg.start) seg.end else seg.start + (len * 0.065f * 24000).toLong()
        val p = ((h - seg.start).toFloat() / (end - seg.start)).coerceIn(0f, 1f)
        val pos = (capStarts[i] + p * len).toInt().coerceIn(0, text.length)
        val ln = layout.getLineForOffset(pos)
        val ls = layout.getLineStart(ln); val le = layout.getLineEnd(ln)
        val within = if (le > ls) (pos - ls).toFloat() / (le - ls) else 0f
        val lineTop = layout.getLineTop(ln).toFloat()
        val lh = (layout.getLineBottom(ln) - layout.getLineTop(ln)).toFloat()
        val yText = lineTop + lh * (0.5f + within * 0.6f - 0.3f)   // glide through the line

        val window = bottom - top
        val reading = top + window * 0.36f
        val target = reading - yText
        capScroll = if (capScroll.isNaN()) target else capScroll + (target - capScroll) * 0.07f

        // colours by height in the window, in layout coordinates
        val y0 = top - capScroll; val y1 = bottom - capScroll; val yr = reading - capScroll
        fun f(y: Float) = ((y - y0) / (y1 - y0)).coerceIn(0f, 1f)
        val stops = floatArrayOf(0f, 0.14f, f(yr - lh * 1.1f), f(yr - lh * 0.55f), f(yr + lh * 0.55f), f(yr + lh * 1.1f), 0.86f, 1f)
        for (k in 1 until stops.size) if (stops[k] < stops[k - 1]) stops[k] = stops[k - 1]
        val dim = a(0xFF7A1C12.toInt(), 0.85f * fade)
        val hot = a(0xFFFF4326.toInt(), fade)
        val pale = a(0xFFB8A6A0.toInt(), 0.55f * fade)
        captionPaint.shader = LinearGradient(0f, y0, 0f, y1,
            intArrayOf(Color.TRANSPARENT, dim, dim, hot, hot, pale, pale, Color.TRANSPARENT), stops, Shader.TileMode.CLAMP)
        c.save()
        c.clipRect(0f, top, width.toFloat(), bottom)
        c.translate(margin, capScroll)
        layout.draw(c)
        c.restore()
        captionPaint.shader = null
    }

    /** simbo/HAL9000's CSS keyframes: a slow breath with a nervous flicker. */
    private fun cssPulse(t: Float): Float {
        val pts = floatArrayOf(0f, 1f, 0.05f, 0f, 0.25f, 0.7f, 0.35f, 0f, 0.5f, 1f, 0.65f, 0f, 0.655f, 0.8f,
            0.665f, 0f, 0.67f, 1f, 0.68f, 0f, 0.75f, 0.7f, 0.9f, 0f, 1f, 1f)
        var k = 0
        while (k < pts.size - 2) {
            val at = pts[k]; val av = pts[k + 1]; val bt = pts[k + 2]; val bv = pts[k + 3]
            if (t in at..bt) return if (bt - at <= 0f) bv else av + (bv - av) * (t - at) / (bt - at)
            k += 2
        }
        return 1f
    }
}
