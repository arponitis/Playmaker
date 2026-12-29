package com.arponitis.playmaker2

import android.Manifest
import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.TextUtils
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast

/**
 * M0 onboarding + debug screen (framework Views, built in code).
 *
 * Grant order that works: 1) Accessibility, 2) Overlay, 3) Notifications
 * (asked automatically), 4) Screen capture consent (per screenshot on
 * Android 14+). Then "Start session" shows the bubble.
 */
class MainActivity : Activity() {

    companion object {
        const val EXTRA_REQUEST_MIC = "request_mic"
    }

    private lateinit var statusView: TextView
    private lateinit var logView: TextView
    private lateinit var tapInput: EditText
    private lateinit var goalInput: EditText

    private val projectionRequestCode = 2001
    private val micRequestCode = 2003

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
        }
        fun add(view: android.view.View) {
            column.addView(view, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = 24 })
        }
        fun label(text: String, size: Float = 16f) = TextView(this).apply {
            this.text = text; textSize = size
        }
        fun button(text: String, action: () -> Unit) = Button(this).apply {
            this.text = text; setOnClickListener { action() }
        }

        add(label("PlayMaker 2.0 — M4 Hardening", 22f))
        statusView = label("")
        add(statusView)

        add(label("1. Permissions", 18f))
        add(button("Grant Accessibility (opens Settings)") {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        })
        add(button("Grant overlay / draw over apps") {
            startActivity(Intent(
                Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:$packageName")
            ))
        })
        add(button("Grant microphone (voice push-to-talk)") {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO),
                micRequestCode)
        })
        add(button("Grant screen capture (MediaProjection)") {
            val manager = getSystemService(MediaProjectionManager::class.java)
            @Suppress("DEPRECATION")
            startActivityForResult(manager.createScreenCaptureIntent(), projectionRequestCode)
        })

        add(label("2. Session", 18f))
        add(button("Start session (bubble + foreground service)") {
            if (!Settings.canDrawOverlays(this)) {
                log("Overlay permission missing — grant it first")
            } else {
                SessionService.start(this)
                log("Session started; bubble should be on screen")
            }
            refreshStatus()
        })
        add(button("Stop session") {
            SessionService.stop(this); log("Session stopped"); refreshStatus()
        })


        add(label("3. Agent (M1)", 18f))
        val prefs = getSharedPreferences(AgentClient.PREFS, MODE_PRIVATE)
        val brainUrlInput = EditText(this).apply {
            hint = "Brain URL, e.g. ws://192.168.1.10:8765/session"
            setText(prefs.getString(AgentClient.KEY_BRAIN_URL,
                AgentClient.DEFAULT_BRAIN_URL))
        }
        add(brainUrlInput)
        goalInput = EditText(this).apply {
            hint = "Goal, e.g. Open Clock and set a 7am alarm"
            setText("Open Clock and set a 7am alarm")
        }
        add(goalInput)
        val allowlistInput = EditText(this).apply {
            hint = "App allowlist (comma-separated, empty = all apps)"
            setText(prefs.getString(AgentClient.KEY_ALLOWLIST, ""))
        }
        add(allowlistInput)
        add(button("🎤 Speak goal (fills the goal field)") {
            if (!VoiceInput.hasMicPermission(this)) {
                requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO),
                    micRequestCode)
            } else if (!VoiceInput.isAvailable(this)) {
                log("No speech recognizer on this device — type the goal")
            } else {
                SessionService.instance?.promoteForMic()
                log("Listening… say your goal")
                VoiceInput.start(this,
                    onPartial = { log("🎤 $it") },
                    onResult = { goal ->
                        goalInput.setText(goal)
                        log("Heard: $goal — tap Run goal")
                    },
                    onError = { log(it) })
            }
        })
        val highlightInput = EditText(this).apply {
            hint = "Pre-tap highlight ms (350 default, 0 = off)"
            setText(prefs.getLong(AgentClient.KEY_HIGHLIGHT_MS,
                AgentClient.DEFAULT_HIGHLIGHT_MS).toString())
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
        }
        add(highlightInput)
        add(button("Toggle spoken narration (currently " +
            if (Narrator.isEnabled(this)) "ON)" else "OFF)") {
            val enabled = !Narrator.isEnabled(this)
            Narrator.setEnabled(this, enabled)
            log("Narration ${if (enabled) "on" else "off"}")
            refreshStatus()
            SessionService.instance?.refreshBubbleButtons()
        })
        add(button("Run goal (needs session + brain)") {
            prefs.edit()
                .putString(AgentClient.KEY_BRAIN_URL, brainUrlInput.text.toString().trim())
                .putString(AgentClient.KEY_ALLOWLIST, allowlistInput.text.toString().trim())
                .putLong(AgentClient.KEY_HIGHLIGHT_MS,
                    highlightInput.text.toString().trim().toLongOrNull()
                        ?: AgentClient.DEFAULT_HIGHLIGHT_MS)
                .apply()
            if (!SessionService.running) {
                log("Start the session first (bubble = confirm gate + STOP)")
            } else if (PlayMakerAccessibilityService.instance == null) {
                log("Accessibility service is OFF")
            } else {
                logView.text = ""
                AgentClient.runGoal(this, goalInput.text.toString().trim(),
                    brainUrlInput.text.toString().trim()) { line ->
                    runOnUiThread {
                        logView.text = (logView.text.toString() + "\n" + line).trim()
                    }
                }
            }
        })
        add(button("Stop agent") {
            AgentClient.stop(); log("Agent stopped")
        })
        add(button("Pause / Resume agent") {
            when {
                !AgentClient.running -> log("No agent running")
                AgentClient.paused -> { AgentClient.resume(); log("Resumed") }
                else -> { AgentClient.pause(); log("Paused — you have control") }
            }
        })

        add(label("4. Security (M4)", 18f))
        val tokenView = label("Pairing token: ${Policy.pairingToken(this)}\n" +
            "Start the brain with: --token <token above>", 14f)
        add(tokenView)
        add(button("Regenerate pairing token") {
            val token = Policy.regenerateToken(this)
            tokenView.text = "Pairing token: $token\n" +
                "Restart the brain with: --token $token"
            log("Pairing token regenerated; restart brain with it")
        })
        add(button("Toggle master kill switch (currently " +
            if (Policy.killSwitchOn(this)) "ON — actions disabled)"
            else "OFF)") {
            val on = !Policy.killSwitchOn(this)
            Policy.setKillSwitch(this, on)
            log(if (on) "Kill switch ON: accessibility actions disabled"
                else "Kill switch OFF: actions re-enabled")
            refreshStatus()
        })
        val sessionMinutesInput = EditText(this).apply {
            hint = "Session grant minutes (auto-expire, default 30)"
            setText(Policy.sessionMinutes(this@MainActivity).toString())
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
        }
        add(sessionMinutesInput)
        add(button("Save session grant minutes") {
            val minutes = sessionMinutesInput.text.toString().trim()
                .toIntOrNull() ?: Policy.DEFAULT_SESSION_MINUTES
            Policy.setSessionMinutes(this, minutes)
            log("Session grant: $minutes min (applies to running session)")
            refreshStatus()
        })
        add(button("Toggle persist screenshots (currently " +
            if (Policy.persistScreenshots(this)) "ON)" else "OFF — in-memory only)") {
            val persist = !Policy.persistScreenshots(this)
            Policy.setPersistScreenshots(this, persist)
            log(if (persist) "Debug screenshots will be saved to app storage"
                else "Screenshots in-memory only (vision never persists)")
            refreshStatus()
        })
        val tier0Input = EditText(this).apply {
            hint = "Tier-0 offline command: open Clock / tap Settings / go back"
            setText("open Clock")
        }
        add(tier0Input)
        add(button("Run Tier-0 command (no brain needed)") {
            val command = Policy.parseTier0(tier0Input.text.toString())
            if (command == null) {
                log("Not a Tier-0 command — use Run goal with the brain")
            } else if (!SessionService.running) {
                log("Start the session first (bubble = confirm gate)")
            } else {
                AgentClient.runTier0(this, command) { line ->
                    runOnUiThread { log(line) }
                }
            }
        })

        add(label("5. Debug actions", 18f))
        tapInput = EditText(this).apply {
            hint = "Text to tap, e.g. Settings"
            setText("Settings")
        }
        add(tapInput)
        add(button("Go Home, then tap text after 1s") {
            val service = PlayMakerAccessibilityService.instance
            if (service == null) { log("Accessibility service is OFF"); return@button }
            service.goHome()
            // Give the launcher a beat to draw before searching the tree.
            window.decorView.postDelayed({
                log(service.tapByText(tapInput.text.toString()))
            }, 1000)
        })
        add(button("Tap text on current screen") {
            val service = PlayMakerAccessibilityService.instance
            log(service?.tapByText(tapInput.text.toString()) ?: "Accessibility service is OFF")
        })
        add(button("Dump UI tree to log + JSON") {
            val service = PlayMakerAccessibilityService.instance
            log(service?.dumpTree() ?: "Accessibility service is OFF")
        })
        add(button("Take one screenshot (needs capture consent + session)") {
            if (!SessionService.running) {
                log("Start the session first (Android 14+ needs the FGS for capture)")
                return@button
            }
            Screenshotter.captureOnce(
                this,
                promoteToMediaProjectionFgs = { SessionService.instance?.promoteForCapture() },
                callback = { log(it); refreshStatus() }
            )
        })

        logView = label("", 13f)
        add(logView)
        setContentView(ScrollView(this).apply { addView(column) })

        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 2002)
        }
        if (intent?.getBooleanExtra(EXTRA_REQUEST_MIC, false) == true &&
            !VoiceInput.hasMicPermission(this)) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO),
                micRequestCode)
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int, permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == micRequestCode) {
            val granted = grantResults.firstOrNull() ==
                PackageManager.PERMISSION_GRANTED
            log(if (granted) "Microphone granted — bubble Talk is ready"
                else "Microphone denied — typed goals still work")
            refreshStatus()
        }
    }

    override fun onResume() {
        super.onResume()
        refreshStatus()
    }

    @Deprecated("M0 uses the simple result API; fine for a debug screen")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == projectionRequestCode) {
            Screenshotter.storeConsent(resultCode, data)
            log(if (Screenshotter.hasConsent) "Screen capture consent granted"
                else "Screen capture consent denied")
            refreshStatus()
        }
    }

    private fun isAccessibilityEnabled(): Boolean {
        val expected = ComponentName(this, PlayMakerAccessibilityService::class.java)
            .flattenToString()
        val enabled = Settings.Secure.getString(
            contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES
        ) ?: return false
        val splitter = TextUtils.SimpleStringSplitter(':').apply { setString(enabled) }
        while (splitter.hasNext()) if (splitter.next().equals(expected, true)) return true
        return false
    }

    private fun refreshStatus() {
        fun mark(ok: Boolean) = if (ok) "✓" else "✗"
        statusView.text = buildString {
            appendLine("${mark(isAccessibilityEnabled())} Accessibility service")
            appendLine("${mark(Settings.canDrawOverlays(this@MainActivity))} Overlay permission")
            appendLine("${mark(Screenshotter.hasConsent)} Screen capture consent (single-use on Android 14+)")
            appendLine("${mark(VoiceInput.hasMicPermission(this@MainActivity))} Microphone permission")
            appendLine("${mark(VoiceInput.isAvailable(this@MainActivity))} Speech recognizer available")
            appendLine("${mark(Narrator.isEnabled(this@MainActivity))} Spoken narration")
            appendLine("${mark(SessionService.running)} Session / bubble running" +
                if (SessionService.running)
                    " (${Policy.sessionMinutesLeft(this@MainActivity)} min left)"
                else "")
            appendLine("${mark(!Policy.killSwitchOn(this@MainActivity))} " +
                "Kill switch " +
                if (Policy.killSwitchOn(this@MainActivity)) "ON (actions disabled)"
                else "off")
            appendLine("Pairing token: ${Policy.pairingToken(this@MainActivity)}")
        }
    }

    private fun log(message: String) {
        logView.text = message
        Toast.makeText(this, message, Toast.LENGTH_LONG).show()
    }
}
