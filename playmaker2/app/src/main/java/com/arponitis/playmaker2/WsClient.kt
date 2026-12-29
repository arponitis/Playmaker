package com.arponitis.playmaker2

import android.util.Base64
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.net.Socket
import java.net.URI
import java.security.SecureRandom

/**
 * Minimal RFC 6455 WebSocket client (dependency-free, ws:// only).
 *
 * LAN transport to the brain: no TLS yet (wss is future work); M4 adds
 * shared-token pairing via the X-PlayMaker-Token handshake header so
 * only this phone can drive a token-configured brain. Text frames,
 * ping->pong, fragmentation on receive, masked sends
 * as the RFC requires of clients. Blocking I/O — call from a worker thread.
 */
class WsClient(private val url: String,
               private val token: String? = null) {

    private var socket: Socket? = null
    private var input: BufferedInputStream? = null
    @Volatile var open = false
        private set

    fun connect(timeoutMs: Int = 5000) {
        val uri = URI(url)
        require(uri.scheme == "ws") { "Only ws:// URLs supported in M1: $url" }
        val host = uri.host ?: throw IllegalArgumentException("Bad brain URL: $url")
        val port = if (uri.port > 0) uri.port else 8765
        val path = if (uri.rawPath.isNullOrEmpty()) "/session" else uri.rawPath

        val s = Socket()
        s.connect(java.net.InetSocketAddress(host, port), timeoutMs)
        s.soTimeout = 0 // blocking reads; stop() closes the socket
        socket = s
        input = BufferedInputStream(s.getInputStream())

        val keyBytes = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val key = Base64.encodeToString(keyBytes, Base64.NO_WRAP)
        val auth = if (!token.isNullOrBlank())
            "X-PlayMaker-Token: $token\r\n" else ""
        val request = "GET $path HTTP/1.1\r\n" +
            "Host: $host:$port\r\n" +
            "Upgrade: websocket\r\nConnection: Upgrade\r\n" +
            "Sec-WebSocket-Key: $key\r\nSec-WebSocket-Version: 13\r\n" +
            auth + "\r\n"
        s.getOutputStream().write(request.toByteArray(Charsets.UTF_8))
        s.getOutputStream().flush()

        val status = readLine()
        check(status.contains("101")) {
            if (status.contains("401"))
                "Brain rejected pairing token — start the brain with " +
                    "--token <token shown in app Security section>"
            else "Brain handshake failed: $status"
        }
        while (true) { // drain headers
            val line = readLine()
            if (line.isEmpty()) break
        }
        open = true
    }

    private fun readLine(): String {
        val buf = ByteArrayOutputStream()
        val inp = input ?: throw IllegalStateException("not connected")
        while (true) {
            val b = inp.read()
            if (b == -1) break
            if (b == '\n'.code) break
            if (b != '\r'.code) buf.write(b)
        }
        return buf.toString(Charsets.UTF_8.name())
    }

    fun sendText(text: String) {
        val payload = text.toByteArray(Charsets.UTF_8)
        val out = socket?.getOutputStream()
            ?: throw IllegalStateException("not connected")
        val header = ByteArrayOutputStream()
        header.write(0x81) // FIN + text
        val n = payload.size
        when {
            n < 126 -> header.write(0x80 or n)
            n < 65536 -> {
                header.write(0x80 or 126)
                header.write(n shr 8); header.write(n and 0xFF)
            }
            else -> {
                header.write(0x80 or 127)
                for (i in 7 downTo 0) header.write((n.toLong() shr (8 * i)).toInt() and 0xFF)
            }
        }
        val mask = ByteArray(4).also { SecureRandom().nextBytes(it) }
        header.write(mask)
        val masked = ByteArray(n) { i -> (payload[i].toInt() xor mask[i % 4].toInt()).toByte() }
        synchronized(out) {
            out.write(header.toByteArray())
            out.write(masked)
            out.flush()
        }
    }

    /** Blocking read of one complete text message; null on close. */
    fun readText(): String? {
        val inp = input ?: return null
        val frag = ByteArrayOutputStream()
        while (true) {
            val b0 = inp.read(); if (b0 == -1) return null
            val b1 = inp.read(); if (b1 == -1) return null
            val fin = b0 and 0x80 != 0
            val opcode = b0 and 0x0F
            val masked = b1 and 0x80 != 0
            var length = (b1 and 0x7F).toLong()
            if (length == 126L) length = (readByte(inp) shl 8 or readByte(inp)).toLong()
            if (length == 127L) {
                length = 0
                repeat(8) { length = length shl 8 or readByte(inp).toLong() }
            }
            val maskKey = if (masked) ByteArray(4) { readByte(inp).toByte() } else null
            val payload = ByteArray(length.toInt())
            var read = 0
            while (read < payload.size) {
                val r = inp.read(payload, read, payload.size - read)
                if (r == -1) return null
                read += r
            }
            if (maskKey != null) {
                for (i in payload.indices) {
                    payload[i] = (payload[i].toInt() xor maskKey[i % 4].toInt()).toByte()
                }
            }
            when (opcode) {
                0x8 -> return null                       // close
                0x9 -> sendPong(payload)                 // ping
                0xA -> Unit                              // pong
                else -> {
                    frag.write(payload)
                    if (fin) return frag.toString(Charsets.UTF_8.name())
                }
            }
        }
    }

    private fun readByte(inp: BufferedInputStream): Int {
        val b = inp.read()
        if (b == -1) throw java.io.EOFException("socket closed mid-frame")
        return b
    }

    private fun sendPong(payload: ByteArray) {
        val out = socket?.getOutputStream() ?: return
        val mask = ByteArray(4).also { SecureRandom().nextBytes(it) }
        val masked = ByteArray(payload.size) { i ->
            (payload[i].toInt() xor mask[i % 4].toInt()).toByte()
        }
        synchronized(out) {
            out.write(0x8A)
            out.write(0x80 or payload.size)
            out.write(mask)
            out.write(masked)
            out.flush()
        }
    }

    fun close() {
        open = false
        try { socket?.close() } catch (_: Exception) {}
        socket = null
        input = null
    }
}
