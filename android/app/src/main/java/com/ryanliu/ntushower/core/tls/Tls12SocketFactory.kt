package com.ryanliu.ntushower.core.tls

import java.net.InetAddress
import java.net.Socket
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/**
 * 将每个新建套接字的协议集固定限制为 TLSv1.2。
 *
 * 设备 ROM 固定为 Android 4.4，其默认启用的协议集包含 TLS 1.0/1.1，现代
 * 服务端会直接拒绝这些版本。OkHttp 通过 [javax.net.ssl.SSLSocketFactory] 建立连接时不会
 * 收窄协议集，因此在工厂层统一限制（代理隧道同样经过该组 createSocket 重载，无遗漏）。
 * 密码套件选择交由 [SecureTls] 的 SSLContext 与 OkHttp 的 ConnectionSpec，此处仅负责协议版本。
 */
class Tls12SocketFactory(private val delegate: SSLSocketFactory) : SSLSocketFactory() {

    override fun getDefaultCipherSuites(): Array<String> = delegate.defaultCipherSuites
    override fun getSupportedCipherSuites(): Array<String> = delegate.supportedCipherSuites

    override fun createSocket(): Socket = patch(delegate.createSocket())
    override fun createSocket(host: String, port: Int): Socket = patch(delegate.createSocket(host, port))

    override fun createSocket(host: String, port: Int, localHost: InetAddress, localPort: Int): Socket =
        patch(delegate.createSocket(host, port, localHost, localPort))

    override fun createSocket(host: InetAddress, port: Int): Socket = patch(delegate.createSocket(host, port))

    override fun createSocket(address: InetAddress, port: Int, localAddress: InetAddress, localPort: Int): Socket =
        patch(delegate.createSocket(address, port, localAddress, localPort))

    override fun createSocket(s: Socket, host: String, port: Int, autoClose: Boolean): Socket =
        patch(delegate.createSocket(s, host, port, autoClose))

    private fun patch(socket: Socket): Socket {
        if (socket is SSLSocket) {
            socket.enabledProtocols = arrayOf("TLSv1.2")
        }
        return socket
    }
}
