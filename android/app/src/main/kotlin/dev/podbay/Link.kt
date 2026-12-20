package dev.podbay

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.os.Looper
import android.util.Log
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.Executors

/**
 * Connection to the Mac daemon. Tries localhost first (USB, via `adb reverse`),
 * then the address Bonjour found (`_hal._tcp`, Wi-Fi). Reconnects forever.
 */
class Link(
    private val ctx: Context,
    private val token: () -> String,
    private val onFrame: (Int, ByteArray) -> Unit,
    private val onState: (Boolean) -> Unit,
) {
    private val tag = "HalLink"
    @Volatile private var running = true
    @Volatile private var socket: Socket? = null
    @Volatile private var out: DataOutputStream? = null
    @Volatile private var nsdTarget: InetSocketAddress? = null
    private val nsd = ctx.getSystemService(NsdManager::class.java)
    private val sender = Executors.newSingleThreadExecutor()   // for sends from the UI thread

    fun start() {
        startDiscovery()
        Thread({ loop() }, "hal-link").start()
        Thread({
            while (running) {
                Thread.sleep(5000)
                if (out != null) send(Hal.PING)
            }
        }, "hal-ping").start()
    }

    fun stop() {
        running = false
        runCatching { socket?.close() }
    }

    fun send(type: Int, payload: ByteArray = ByteArray(0)): Boolean {
        val o = out ?: return false
        if (Looper.myLooper() == Looper.getMainLooper()) {
            // Android forbids network I/O on the UI thread: the write would throw, and
            // closing the socket over it made every tap drop the connection
            sender.execute { send(type, payload) }
            return true
        }
        return try {
            synchronized(o) {
                o.writeByte(type); o.writeInt(payload.size); o.write(payload); o.flush()
            }
            true
        } catch (e: Exception) {
            runCatching { socket?.close() }
            false
        }
    }

    fun sendJson(type: Int, obj: JSONObject) = send(type, obj.toString().toByteArray())

    private fun loop() {
        var backoff = 500L
        while (running) {
            val tok = token()
            Hal.paired = tok.isNotEmpty()
            if (tok.isEmpty()) { Thread.sleep(1000); continue }
            val targets = listOfNotNull(InetSocketAddress("127.0.0.1", Hal.PORT), nsdTarget)
            for (t in targets) {
                if (!running) return
                val s = Socket()
                try {
                    s.tcpNoDelay = true
                    s.connect(t, if (t.address.isLoopbackAddress) 500 else 2000)
                    // the Mac is silent while idle, so no read timeout: a clean daemon exit
                    // closes the socket, and a vanished Mac makes the 5 s pings fail
                    s.keepAlive = true
                    session(s, if (t.address.isLoopbackAddress) "usb" else "wifi", tok)
                    backoff = 500L
                } catch (e: Exception) {
                    Log.d(tag, "connect $t: $e")
                } finally {
                    runCatching { s.close() }
                    if (out != null || Hal.connected) {
                        out = null; socket = null
                        Hal.connected = false; onState(false)
                    }
                }
            }
            Thread.sleep(backoff)
            backoff = minOf(backoff * 2, 4000L)
        }
    }

    private fun session(s: Socket, via: String, tok: String) {
        socket = s
        val input = DataInputStream(BufferedInputStream(s.getInputStream(), 1 shl 16))
        out = DataOutputStream(BufferedOutputStream(s.getOutputStream(), 1 shl 14))
        sendJson(Hal.HELLO, JSONObject().put("token", tok).put("device", Build.MODEL))
        while (running) {
            val type = input.readUnsignedByte()
            val len = input.readInt()
            if (len < 0 || len > (4 shl 20)) throw IllegalStateException("bad frame")
            val payload = ByteArray(len)
            input.readFully(payload)
            if (type == Hal.HELLO_OK) {
                Hal.via = via; Hal.connected = true; onState(true)
                Log.i(tag, "connected via $via")
            } else {
                onFrame(type, payload)
            }
        }
    }

    // ------------------------------------------------------------ Bonjour

    private fun startDiscovery() {
        nsd.discoverServices("_hal._tcp", NsdManager.PROTOCOL_DNS_SD, object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(serviceType: String) {}
            override fun onDiscoveryStopped(serviceType: String) {}
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                Log.w(tag, "discovery failed: $errorCode")
            }
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
            override fun onServiceFound(info: NsdServiceInfo) = resolve(info)
            override fun onServiceLost(info: NsdServiceInfo) { nsdTarget = null }
        })
    }

    @Suppress("DEPRECATION")
    private fun resolve(info: NsdServiceInfo) {
        nsd.resolveService(info, object : NsdManager.ResolveListener {
            override fun onResolveFailed(info: NsdServiceInfo, errorCode: Int) {
                Log.w(tag, "resolve failed: $errorCode")
            }
            override fun onServiceResolved(info: NsdServiceInfo) {
                val host = info.host ?: return
                nsdTarget = InetSocketAddress(host, info.port)
                Log.i(tag, "found ${info.serviceName} at $nsdTarget")
            }
        })
    }
}
