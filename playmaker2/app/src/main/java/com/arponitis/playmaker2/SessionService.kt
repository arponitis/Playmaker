package com.arponitis.playmaker2

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast

/**
 * Foreground session service + overlay bubble.
 *
 * The bubble is the user's kill switch and status readout while another
 * app is in front: status line, "Tap: Settings" preset, "Dump tree", and
 * STOP (removes overlay, stops the service). Draggable by its status bar.
 *
 * FGS typing (Android 14+): we start as specialUse. Before a screenshot,
 * [promoteForCapture] re-calls startForeground adding the mediaProjection
 * type, which must be active before createVirtualDisplay().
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

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        running = true
        instance = this
        startForegroundTyped(mediaProjection = false)
        showBubble()
        setStatus("Session running. Accessibility: " +
            if (PlayMakerAccessibilityService.instance != null) "on" else "OFF")
        return START_STICKY
    }

    override fun onDestroy() {
        AgentClient.stop()
        hideConfirm()
        running = false
        if (instance === this) instance = null
        hideBubble()
        super.onDestroy()
    }

    private fun startForegroundTyped(mediaProjection: Boolean) {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "PlayMaker session", NotificationManager.IMPORTANCE_LOW)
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
            if (mediaProjection) type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
            startForeground(NOTIFICATION_ID, notification, type)
        } else if (Build.VERSION.SDK_INT >= 29) {
            val type = if (mediaProjection) ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION else 0
            startForeground(NOTIFICATION_ID, notification, type)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    /** Called by Screenshotter right before createVirtualDisplay(). */
    fun promoteForCapture() = startForegroundTyped(mediaProjection = true)

    // ------------------------------------------------------------- bubble

    private fun showBubble() {
        if (bubble != null) return
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "Overlay permission missing — grant it in the app", Toast.LENGTH_LONG).show()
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
        }
        root.addView(statusView)

        fun bubbleButton(label: String, action: () -> String) {
            root.addView(Button(this).apply {
                text = label
                setOnClickListener { setStatus(action()) }
            })
        }
        // M0 exit-test preset; M1 replaces presets with agent steps.
        bubbleButton("Tap: Settings") {
            PlayMakerAccessibilityService.instance?.tapByText("Settings")
                ?: "Accessibility service is OFF"
        }
        bubbleButton("Dump tree") {
            PlayMakerAccessibilityService.instance?.dumpTree()
                ?: "Accessibility service is OFF"
        }
        root.addView(Button(this).apply {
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
    }

    private fun hideBubble() {
        bubble?.let { try { windowManager?.removeView(it) } catch (_: Exception) {} }
        bubble = null
        statusView = null
    }


    // ------------------------------------------------- M1: agent status

    /** Status line updates from the agent loop (any thread). */
    fun setAgentStatus(text: String) {
        statusView?.post { setStatus(text) }
    }

    /**
     * Confirm-gate overlay: Approve / Deny for a consequential action.
     * Shown over the target app; [callback] fires exactly once.
     * Fails closed in AgentClient on timeout / no session.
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
        android.os.Handler(mainLooper).post {
            hideConfirm()
            confirmView = root
            try { wm.addView(root, params) } catch (_: Exception) { callback(false) }
        }
    }

    fun hideConfirm() {
        val view = confirmView ?: return
        confirmView = null
        android.os.Handler(mainLooper).post {
            try { windowManager?.removeView(view) } catch (_: Exception) {}
        }
    }

    private fun setStatus(text: String) {
        statusView?.text = "PlayMaker 2.0\n$text"
    }
}
