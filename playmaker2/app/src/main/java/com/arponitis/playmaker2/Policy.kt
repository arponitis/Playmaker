package com.arponitis.playmaker2

import android.content.Context
import java.security.SecureRandom

/**
 * M4 phone-authoritative safety policy.
 *
 * Everything here lives in app prefs and is enforced on the phone
 * regardless of what the brain sends. Brain messages carry no policy
 * fields that this code reads: a rogue/compromised brain cannot widen
 * the allowlist, disable the confirm gate, clear the kill switch, or
 * extend the session. Mirrors brain/playmaker_brain/policy.py +
 * dsl.py CONFIRM_PATTERNS + redaction.py.
 */
object Policy {

    const val KEY_KILL_SWITCH = "master_kill_switch"
    const val KEY_SESSION_MINUTES = "session_minutes"
    const val KEY_SESSION_STARTED_AT = "session_started_at_ms"
    const val KEY_PAIRING_TOKEN = "pairing_token"
    const val KEY_PERSIST_SCREENSHOTS = "persist_screenshots"
    const val DEFAULT_SESSION_MINUTES = 30

    private fun prefs(context: Context) =
        context.getSharedPreferences(AgentClient.PREFS, Context.MODE_PRIVATE)

    // ------------------------------------------------------ kill switch

    /** Master kill switch: no accessibility actions until re-enabled
     *  in the app. Reads (tree dump/snapshot) stay available. */
    fun killSwitchOn(context: Context): Boolean =
        prefs(context).getBoolean(KEY_KILL_SWITCH, false)

    fun setKillSwitch(context: Context, on: Boolean) {
        prefs(context).edit().putBoolean(KEY_KILL_SWITCH, on).apply()
        if (on) AgentClient.stop()
    }

    // --------------------------------------------------- session grant

    fun sessionMinutes(context: Context): Int =
        prefs(context).getInt(KEY_SESSION_MINUTES, DEFAULT_SESSION_MINUTES)
            .coerceIn(1, 24 * 60)

    fun setSessionMinutes(context: Context, minutes: Int) {
        prefs(context).edit()
            .putInt(KEY_SESSION_MINUTES, minutes.coerceIn(1, 24 * 60))
            .apply()
    }

    /** Called when the session (bubble) starts: grant window opens. */
    fun markSessionStart(context: Context) {
        prefs(context).edit()
            .putLong(KEY_SESSION_STARTED_AT, System.currentTimeMillis())
            .apply()
    }

    fun sessionExpired(context: Context): Boolean {
        if (!SessionService.running) return false
        val started = prefs(context).getLong(KEY_SESSION_STARTED_AT, 0L)
        if (started == 0L) return false
        val limitMs = sessionMinutes(context) * 60_000L
        return System.currentTimeMillis() - started > limitMs
    }

    fun sessionMinutesLeft(context: Context): Long {
        val started = prefs(context).getLong(KEY_SESSION_STARTED_AT, 0L)
        if (started == 0L || !SessionService.running) return -1
        val leftMs = sessionMinutes(context) * 60_000L -
            (System.currentTimeMillis() - started)
        return (leftMs / 60_000L).coerceAtLeast(0)
    }

    // ---------------------------------------------------- pairing token

    /** Phone-generated pairing token. Shown in the app; the brain is
     *  started with --token <this> and rejects other LAN clients. */
    fun pairingToken(context: Context): String {
        val existing = prefs(context).getString(KEY_PAIRING_TOKEN, "") ?: ""
        if (existing.isNotBlank()) return existing
        return regenerateToken(context)
    }

    fun regenerateToken(context: Context): String {
        val alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
        val random = SecureRandom()
        val raw = buildString {
            repeat(20) { append(alphabet[random.nextInt(alphabet.length)]) }
        }
        val grouped = raw.chunked(5).joinToString("-")
        prefs(context).edit().putString(KEY_PAIRING_TOKEN, grouped).apply()
        return grouped
    }

    // ------------------------------------------------------ screenshots

    /** Default false: screenshots are in-memory only (vision path).
     *  The debug "take one screenshot" persists only if enabled. */
    fun persistScreenshots(context: Context): Boolean =
        prefs(context).getBoolean(KEY_PERSIST_SCREENSHOTS, false)

    fun setPersistScreenshots(context: Context, persist: Boolean) {
        prefs(context).edit().putBoolean(KEY_PERSIST_SCREENSHOTS, persist)
            .apply()
    }

    // ----------------------------------------------------- confirm gate

    // Mirrors brain CONFIRM_PATTERNS (dsl.py). Phone does not trust
    // the brain's needs_confirm flag alone.
    val CONFIRM_RE = Regex(
        """\b(send|pay|payment|delete|remove|purchase|buy|place order|checkout|log ?in|sign in|transfer|confirm|subscribe|book|call|share|withdraw|deposit|authorize|approve|grant|install|uninstall|erase|factory reset|unsubscribe|cancel (subscription|order|booking))\b""",
        RegexOption.IGNORE_CASE
    )

    // -------------------------------------------------------- redaction

    // Mirrors brain/redaction.py. Applied to narration, tree dumps,
    // and anything logged/shown that came from screen content.
    private val SECRET_PHRASE_RE = Regex(
        """\b(password|passcode|otp|one[- ]time code|verification code|security code|pin|api[- ]?key|access token|auth token)(\s*(?:is|:|=)\s*|\s+)(\S+)""",
        RegexOption.IGNORE_CASE
    )
    private val EMAIL_RE = Regex("""\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b""")
    private val SSN_RE = Regex("""\b\d{3}[ -]\d{2}[ -]\d{4}\b""")
    private val CARD_GROUPED_RE =
        Regex("""\b(?:\d{4}[ -]){3}\d{4}\b|\b\d{4}[ -]\d{6}[ -]\d{5}\b""")
    private val PHONE_RE = Regex(
        """(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)[ .-]?|\d{3}[ .-])\d{3}[ .-]\d{4}\b|\+\d{1,3}(?:[ .-]\d{2,4}){2,4}\b"""
    )
    private val LONG_DIGITS_RE = Regex("""\b(?:\d[ -]?){9,}\d\b""")
    private val CODE_RE =
        Regex("""\b\d{4,8}\b|\b\d{2,4}(?:[ -]\d{2,4}){1,2}\b""")

    private fun luhnOk(digits: String): Boolean {
        var total = 0
        digits.reversed().forEachIndexed { i, ch ->
            var d = ch.digitToInt()
            if (i % 2 == 1) {
                d *= 2
                if (d > 9) d -= 9
            }
            total += d
        }
        return digits.isNotEmpty() && total % 10 == 0
    }

    fun redactSensitive(text: String): String {
        var out = SECRET_PHRASE_RE.replace(text, "$1 [redacted]")
        out = EMAIL_RE.replace(out, "[redacted email]")
        out = SSN_RE.replace(out, "[redacted ssn]")
        out = CARD_GROUPED_RE.replace(out) { m ->
            if (luhnOk(m.value.filter { it.isDigit() })) "[redacted card]"
            else m.value
        }
        out = PHONE_RE.replace(out, "[redacted phone]")
        out = LONG_DIGITS_RE.replace(out, "[redacted number]")
        return out
    }

    fun redactForSpeech(text: String): String =
        CODE_RE.replace(redactSensitive(text), "[redacted code]")

    // ------------------------------------------------------------ Tier-0

    data class Tier0Command(val kind: String, val arg: String = "")

    /**
     * Deterministic on-device commands (no brain, no model):
     * "open Clock", "tap Settings", "go back", "go home".
     * Returns null for anything else — that needs the brain.
     * Consequential tap targets still hit the confirm gate in the
     * caller; Tier-0 is not a gate bypass.
     */
    fun parseTier0(text: String): Tier0Command? {
        val t = text.trim().trimEnd('.', '!', '?').trim()
        val lower = t.lowercase()
        return when {
            lower in listOf("back", "go back") -> Tier0Command("back")
            lower in listOf("home", "go home", "home screen") ->
                Tier0Command("home")
            lower.startsWith("open ") && t.length > 5 ->
                Tier0Command("open_app", t.substring(5).trim())
            lower.startsWith("launch ") && t.length > 7 ->
                Tier0Command("open_app", t.substring(7).trim())
            lower.startsWith("tap ") && t.length > 4 ->
                Tier0Command("tap_text", t.substring(4).trim())
            lower.startsWith("click ") && t.length > 6 ->
                Tier0Command("tap_text", t.substring(6).trim())
            lower.startsWith("press ") && t.length > 6 ->
                Tier0Command("tap_text", t.substring(6).trim())
            else -> null
        }
    }
}
