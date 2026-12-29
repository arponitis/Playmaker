package com.arponitis.playmaker2

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.RectF
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Foreground session service + overlay bubble.
 *
 * The bubble is the user's kill switch and status readout while another
 * app is in front. M3 controls:
 * - 🎤 Talk: voice push-to-talk goal (SpeechRecognizer). Falls back to
 *   the typed goal in MainActivity when mic permission / recognizer is
 *   unavailable.
 * - ⏸ Pause / ▶ Resume: take over mid-task; in-flight step cancelled.
 * - 🔊/🔇 Narrate: spoken step narration toggle (persisted).
 * - Tap: Settings / Dump tree: M0 debug presets.
 * - STOP: removes overlay, stops agent + service. Always works.
 *
 * Also owns the pre-tap highlight ring overlay (non-touchable).
 *
 * FGS typing (Android 14+): start as specialUse; promoteForCapture()
 * adds mediaProjection before createVirtualDisplay(), promoteForMic()
 * adds microphone before listening. Promotions accumulate — re-calling
 * startForeground never drops a type another feature still needs.
 */
class SessionService : Service() {

    companion object {
        private const val CHANNEL_ID = "playmaker2_session"
        private const val NOTIFICATION_ID = 1001
        @Volatile var running: Boolean = false
            private set
        @Volatile var instance: SessionService? = null
            private set

        fun start(context: Context) {
            val intent = Intent(context, SessionService::class.java)
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent)
            else context.startService(intent)
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, SessionService::class.java))
        }
    }

    private var windowManager: WindowManager? = null
    private var bubble: View? = null
    private var statusView: TextView? = null
    private var confirmView: View? = null
    private var highlightView: HighlightView? = null
    private var talkButton: Button? = null
    private var pauseButton: Button? = null
    private var narrateButton: Button? = null
    private var capturePromoted = false
    private var micPromoted = false

    override fun onBind(intent: Intent?): IBinder? = null

    private val expiryHandler = Handler(Looper.getMainLooper())
    private val expiryCheck = object : Runnable {
        override fun run() {
            if (!running) return
            if (Policy.sessionExpired(this@SessionService)) {
                // Session grant auto-expires (M4): stop agent + bubble.
                // Re-starting the session in the app re-grants.
                Toast.makeText(this@SessionService,
                    "PlayMaker session expired — restart in the app",
                    Toast.LENGTH_LONG).show()
                AgentClient.stop()
                stopSelf()
                return
            }
            expiryHandler.postDelayed(this, 30_000)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        running = true
        instance = this
        Policy.markSessionStart(this)
        expiryHandler.removeCallbacks(expiryCheck)
        expiryHandler.postDelayed(expiryCheck, 30_000)
        startForegroundTyped()
        showBubble()
        setStatus("Session running. Accessibility: " +
            if (PlayMakerAccessibilityService.instance != null) "on" else "OFF")
        return START_STICKY
    }

    override fun onDestroy() {
        expiryHandler.removeCallbacks(expiryCheck)
        AgentClient.stop()
        VoiceInput.stop()
        Narrator.stop()
        hideConfirm()
        hideHighlight()
        running = false
        if (instance === this) instance = null
        hideBubble()
        super.onDestroy()
    }

    private fun startForegroundTyped() {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "PlayMaker session",
                NotificationManager.IMPORTANCE_LOW)
        )
        val openApp = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE
        )
        val notification: Notification = Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("PlayMaker 2.0 session")
            .setContentText("Bubble is on screen. STOP ends the session.")
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentIntent(openApp)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 34) {
            var type = ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            if (capturePromoted) {
                type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
            }
            if (micPromoted) {
                type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            }
            startForeground(NOTIFICATION_ID, notification, type)
        } else if (Build.VERSION.SDK_INT >= 29) {
            var type = 0
            if (capturePromoted) {
                type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
            }
            if (micPromoted) {
                type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            }
            startForeground(NOTIFICATION_ID, notification, type)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    /** Called by Screenshotter right before createVirtualDisplay(). */
    fun promoteForCapture() {
        capturePromoted = true
        startForegroundTyped()
    }

    /** Called before SpeechRecognizer starts listening. */
    fun promoteForMic() {
        micPromoted = true
        startForegroundTyped()
    }

    // ------------------------------------------------------------- bubble

    private fun showBubble() {
        if (bubble != null) return
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this,
                "Overlay permission missing — grant it in the app",
                Toast.LENGTH_LONG).show()
            return
        }
        windowManager = getSystemService(WindowManager::class.java)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.argb(230, 24, 24, 28))
            setPadding(24, 16, 24, 16)
        }
        statusView = TextView(this).apply {
            text = "PlayMaker 2.0"
            setTextColor(Color.WHITE)
            textSize = 13f
            maxWidth = 720
        }
        root.addView(statusView)

        fun row(vararg buttons: Button) {
            val layout = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
            }
            buttons.forEach { layout.addView(it) }
            root.addView(layout)
        }
        fun bubbleButton(label: String, action: () -> Unit) = Button(this).apply {
            text = label
            textSize = 13f
            setOnClickListener { action() }
        }

        talkButton = bubbleButton("🎤 Talk") { onTalk() }
        pauseButton = bubbleButton("⏸ Pause") { onPauseResume() }
        row(talkButton!!, pauseButton!!)

        narrateButton = bubbleButton(narrateLabel()) {
            val enabled = !Narrator.isEnabled(this)
            Narrator.setEnabled(this, enabled)
            setStatus("Narration ${if (enabled) "on" else "off"}")
            refreshBubbleButtons()
        }
        row(narrateButton!!, bubbleButton("Dump tree") {
            setStatus(PlayMakerAccessibilityService.instance?.dumpTree()
                ?: "Accessibility service is OFF")
        })

        row(bubbleButton("Tap: Settings") {
            setStatus(PlayMakerAccessibilityService.instance
                ?.tapByText("Settings") ?: "Accessibility service is OFF")
        }, Button(this).apply {
            text = "STOP"
            setTextColor(Color.RED)
            setOnClickListener { AgentClient.stop(); stopSelf() }
        })

        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            // TYPE_APPLICATION_OVERLAY is the only overlay type allowed
            // for normal apps since Android 8.
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = 24; y = 200
        }

        // Drag by the status line so buttons stay tappable.
        var downX = 0f; var downY = 0f; var startX = 0; var startY = 0
        statusView?.setOnTouchListener { _, event ->
            when (event.action) {
                MotionEvent.ACTION_DOWN -> {
                    downX = event.rawX; downY = event.rawY
                    startX = params.x; startY = params.y; true
                }
                MotionEvent.ACTION_MOVE -> {
                    params.x = startX + (event.rawX - downX).toInt()
                    params.y = startY + (event.rawY - downY).toInt()
                    windowManager?.updateViewLayout(root, params); true
                }
                else -> false
            }
        }

        bubble = root
        windowManager?.addView(root, params)
        refreshBubbleButtons()
    }

    private fun hideBubble() {
        bubble?.let { try { windowManager?.removeView(it) } catch (_: Exception) {} }
        bubble = null
        statusView = null
        talkButton = null
        pauseButton = null
        narrateButton = null
    }

    private fun narrateLabel(): String =
        if (Narrator.isEnabled(this)) "🔊 Narrate" else "🔇 Muted"

    /** Sync Talk/Pause/Narrate labels with live state (any thread). */
    fun refreshBubbleButtons() {
        Handler(Looper.getMainLooper()).post {
            talkButton?.text = if (VoiceInput.isListening) "🎤 Listening…"
                               else "🎤 Talk"
            pauseButton?.text = when {
                !AgentClient.running -> "⏸ Pause"
                AgentClient.paused -> "▶ Resume"
                else -> "⏸ Pause"
            }
            narrateButton?.text = narrateLabel()
        }
    }

    // -------------------------------------------------------- M3: voice

    private fun onTalk() {
        if (VoiceInput.isListening) {
            VoiceInput.stop()
            setStatus("Voice cancelled")
            refreshBubbleButtons()
            return
        }
        if (AgentClient.running) {
            setStatus("Agent already running — Pause or STOP first")
            return
        }
        if (!VoiceInput.hasMicPermission(this)) {
            setStatus("Microphone permission needed — opening app")
            openMainActivity(requestMic = true)
            return
        }
        if (!VoiceInput.isAvailable(this)) {
            setStatus("No speech recognizer — type the goal in the app")
            openMainActivity(requestMic = false)
            return
        }
        promoteForMic()
        setStatus("Listening… say your goal")
        VoiceInput.start(
            this,
            onPartial = { partial -> setStatus("🎤 $partial") },
            onResult = { goal ->
                refreshBubbleButtons()
                // M4 Tier-0: deterministic commands run on-device,
                // no brain needed. Anything else is a brain goal.
                val tier0 = Policy.parseTier0(goal)
                if (tier0 != null) {
                    setStatus("Tier-0: $goal")
                    AgentClient.runTier0(this, tier0) { line ->
                        setAgentStatus(line)
                    }
                    return@start
                }
                setStatus("Goal: $goal")
                val prefs = getSharedPreferences(AgentClient.PREFS, MODE_PRIVATE)
                val brainUrl = prefs.getString(
                    AgentClient.KEY_BRAIN_URL, AgentClient.DEFAULT_BRAIN_URL)
                    ?: AgentClient.DEFAULT_BRAIN_URL
                AgentClient.runGoal(this, goal, brainUrl) { line ->
                    setAgentStatus(line)
                }
                refreshBubbleButtons()
            },
            onError = { error ->
                refreshBubbleButtons()
                setStatus("$error — tap Talk to retry, or type the goal")
            }
        )
        refreshBubbleButtons()
    }

    private fun openMainActivity(requestMic: Boolean) {
        val intent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (requestMic) putExtra(MainActivity.EXTRA_REQUEST_MIC, true)
        }
        startActivity(intent)
    }

    private fun onPauseResume() {
        when {
            !AgentClient.running ->
                setStatus("No agent running — Talk or Run goal first")
            AgentClient.paused -> AgentClient.resume()
            else -> AgentClient.pause()
        }
        refreshBubbleButtons()
    }

    // ------------------------------------------------- agent status/confirm

    /** Status line updates from the agent loop (any thread). */
    fun setAgentStatus(text: String) {
        statusView?.post { setStatus(text) }
    }

    /**
     * Confirm-gate overlay: Approve / Deny for a consequential action.
     * Shown over the target app; [callback] fires exactly once.
     * Fails closed in AgentClient on timeout / pause / no session.
     */
    fun showConfirm(description: String, callback: (Boolean) -> Unit) {
        val wm = windowManager ?: getSystemService(WindowManager::class.java)
            .also { windowManager = it }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.argb(245, 40, 24, 24))
            setPadding(40, 32, 40, 32)
        }
        root.addView(TextView(this).apply {
            text = "PlayMaker wants to:\n$description"
            setTextColor(Color.WHITE)
            textSize = 16f
        })
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
        }
        var answered = false
        fun answer(yes: Boolean) {
            if (answered) return
            answered = true
            hideConfirm()
            callback(yes)
        }
        row.addView(Button(this).apply {
            text = "Approve"
            setOnClickListener { answer(true) }
        })
        row.addView(Button(this).apply {
            text = "Deny"
            setTextColor(Color.RED)
            setOnClickListener { answer(false) }
        })
        root.addView(row)
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.CENTER }
        // Overlay windows must be added on the main thread.
        Handler(Looper.getMainLooper()).post {
            hideConfirm()
            confirmView = root
            try { wm.addView(root, params) } catch (_: Exception) { callback(false) }
        }
    }

    fun hideConfirm() {
        val view = confirmView ?: return
        confirmView = null
        Handler(Looper.getMainLooper()).post {
            try { windowManager?.removeView(view) } catch (_: Exception) {}
        }
    }

    // ------------------------------------------------ M3: highlight ring

    /**
     * Show the pre-tap highlight ring at [bounds] (screen pixels).
     * Blocks until the overlay is added (agent thread), so the ring is
     * actually visible for the configured dwell before the tap fires.
     */
    fun showHighlight(bounds: Rect) {
        if (!Settings.canDrawOverlays(this)) return
        val latch = CountDownLatch(1)
        Handler(Looper.getMainLooper()).post {
            try {
                val wm = windowManager
                    ?: getSystemService(WindowManager::class.java)
                        .also { windowManager = it }
                val view = highlightView ?: HighlightView(this).also {
                    highlightView = it
                    val params = WindowManager.LayoutParams(
                        WindowManager.LayoutParams.MATCH_PARENT,
                        WindowManager.LayoutParams.MATCH_PARENT,
                        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                            WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                        PixelFormat.TRANSLUCENT
                    )
                    wm.addView(it, params)
                }
                view.target = RectF(bounds)
                view.invalidate()
            } catch (_: Exception) {
                // Highlight is trust UX, never a reason to fail the tap.
            } finally {
                latch.countDown()
            }
        }
        latch.await(500, TimeUnit.MILLISECONDS)
    }

    fun hideHighlight() {
        val view = highlightView ?: return
        Handler(Looper.getMainLooper()).post {
            view.target = null
            view.invalidate()
        }
    }

    private class HighlightView(context: Context) : View(context) {
        var target: RectF? = null
        private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 8f
            color = Color.rgb(255, 140, 0) // orange: visible on light+dark
        }
        private val dotPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
            color = Color.rgb(255, 140, 0)
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val rect = target ?: return
            val inset = RectF(rect).apply { inset(-10f, -10f) }
            canvas.drawRoundRect(inset, 28f, 28f, ringPaint)
            canvas.drawCircle(rect.centerX(), rect.centerY(), 12f, dotPaint)
        }
    }

    private fun setStatus(text: String) {
        statusView?.text = "PlayMaker 2.0\n$text"
    }
}
