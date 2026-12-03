package com.pantryproof.prototype.data

import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.UnknownHostException
import javax.net.ssl.SNIHostName
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/** The receipt transport owns the raw socket so cancellation can close it during TLS too. */
internal interface ReceiptBackendSession {
    val authority: String
    fun credential(): String?
    fun connect(socket: Socket, remainingConnectMillis: () -> Int): Socket
}

/** The APK specifies one approved host. Session access stays in app-process memory. */
internal object DemoReceiptBackend {
    private val bearerSyntax = Regex("[0-9a-f]{64}")
    private var active: Session? = null

    class Session internal constructor(private val host: String, credential: String) : ReceiptBackendSession {
        override val authority = host

        @Volatile
        private var bearer: String? = credential

        override fun credential(): String? = bearer

        override fun connect(socket: Socket, remainingConnectMillis: () -> Int): Socket {
            val address = InetAddress.getAllByName(host).firstOrNull { it is Inet4Address && it.isSiteLocalAddress }
                ?: throw UnknownHostException("The receipt server has no private LAN address.")
            socket.connect(InetSocketAddress(address, 443), remainingConnectMillis())
            val factory = SSLSocketFactory.getDefault() as SSLSocketFactory
            val tlsSocket = factory.createSocket(socket, host, 443, true) as SSLSocket
            try {
                tlsSocket.sslParameters = tlsSocket.sslParameters.apply {
                    endpointIdentificationAlgorithm = "HTTPS"
                    serverNames = listOf(SNIHostName(host))
                    protocols = protocols.filter { it == "TLSv1.2" || it == "TLSv1.3" }.toTypedArray()
                }
                tlsSocket.soTimeout = remainingConnectMillis()
                tlsSocket.startHandshake()
                return tlsSocket
            } catch (failure: Exception) {
                runCatching { tlsSocket.close() }
                throw failure
            }
        }

        internal fun clear() { bearer = null }
    }

    fun configure(fixedHost: String, credential: String): Session? {
        if (fixedHost.isEmpty() || !bearerSyntax.matches(credential)) return null
        clear(active)
        return Session(fixedHost, credential).also { active = it }
    }

    fun current(): Session? = active

    fun clear(session: Session?) {
        if (session == null || active !== session) return
        session.clear()
        active = null
    }
}
