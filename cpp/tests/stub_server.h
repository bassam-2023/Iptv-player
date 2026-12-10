#pragma once
// A small programmable HTTP server for the tests. The app itself doesn't link QtNetwork.

#include <QHash>
#include <QMutex>
#include <QObject>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTest>
#include <QThread>
#include <QTimer>

#include <atomic>
#include <functional>

struct Answer {
    int status = 200;
    QByteArray body;
    QByteArray extraHeaders;
    int delayMs = 0;
    bool neverAnswer = false;
    qint64 claimLength = -1;  // say the body is this long, send what there is, and hang up
};

// One thread, one socket at a time is enough for a client that blocks.
class StubServer : public QObject {
public:
    StubServer()
    {
        m_thread.start();
        moveToThread(&m_thread);
        QMetaObject::invokeMethod(this, [this] { listen(); }, Qt::BlockingQueuedConnection);
    }
    ~StubServer() override
    {
        QMetaObject::invokeMethod(this, [this] { stop(); }, Qt::BlockingQueuedConnection);
        m_thread.quit();
        m_thread.wait();
    }

    QString base() const { return QStringLiteral("http://127.0.0.1:%1").arg(m_port.load()); }
    int port() const { return m_port.load(); }

    void setHandler(std::function<Answer(const QByteArray &)> handler)
    {
        QMutexLocker guard(&m_lock);
        m_handler = std::move(handler);
        m_requests = 0;
        m_lastTarget.clear();
    }
    int requests()
    {
        QMutexLocker guard(&m_lock);
        return m_requests;
    }
    QByteArray lastTarget()
    {
        QMutexLocker guard(&m_lock);
        return m_lastTarget;
    }
    QByteArray lastHeaders()
    {
        QMutexLocker guard(&m_lock);
        return m_lastHeaders;
    }

private:
    void listen()
    {
        m_server = new QTcpServer(this);
        QVERIFY(m_server->listen(QHostAddress::LocalHost));
        m_port = m_server->serverPort();
        QObject::connect(m_server, &QTcpServer::newConnection, this, [this] {
            while (QTcpSocket *socket = m_server->nextPendingConnection())
                QObject::connect(socket, &QTcpSocket::readyRead, this, [this, socket] { onReadable(socket); });
        });
    }
    void stop()
    {
        delete m_server;
        m_server = nullptr;
    }
    void onReadable(QTcpSocket *socket)
    {
        m_buffers[socket] += socket->readAll();
        QByteArray &buffer = m_buffers[socket];
        const qsizetype end = buffer.indexOf("\r\n\r\n");
        if (end < 0)
            return;
        const QByteArray head = buffer.left(end);
        buffer.clear();
        const QByteArray target = head.left(head.indexOf("\r\n")).split(' ').value(1);
        std::function<Answer(const QByteArray &)> handler;
        {
            QMutexLocker guard(&m_lock);
            ++m_requests;
            m_lastTarget = target;
            m_lastHeaders = head;
            handler = m_handler;
        }
        const Answer answer = handler ? handler(target) : Answer{};
        if (answer.neverAnswer)
            return;
        const auto send = [socket, answer] {
            QByteArray out = "HTTP/1.1 " + QByteArray::number(answer.status) + " X\r\nContent-Type: application/json\r\nContent-Length: "
                + QByteArray::number(answer.claimLength >= 0 ? answer.claimLength : answer.body.size()) + "\r\n" + answer.extraHeaders + "\r\n" + answer.body;
            socket->write(out);
            socket->flush();
            if (answer.claimLength >= 0)
                socket->disconnectFromHost();
        };
        if (answer.delayMs > 0)
            QTimer::singleShot(answer.delayMs, this, send);
        else
            send();
    }

    QThread m_thread;
    QTcpServer *m_server = nullptr;
    std::atomic<int> m_port{0};
    QMutex m_lock;
    std::function<Answer(const QByteArray &)> m_handler;
    int m_requests = 0;
    QByteArray m_lastTarget;
    QByteArray m_lastHeaders;
    QHash<QTcpSocket *, QByteArray> m_buffers;
};
