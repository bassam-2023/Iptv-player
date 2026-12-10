#include "ui/workers.h"

#include "logging.h"

#include <QHash>
#include <QMetaObject>
#include <QMutex>
#include <QRunnable>
#include <QThreadPool>

namespace workers {

namespace {

constexpr int kImageThreads = 6;

class Job;

QMutex g_lock;
QHash<JobId, Job *> g_queuedImages;  // queued, not yet started
JobId g_nextId = 1;

QThreadPool *imagePool()
{
    static QThreadPool *pool = [] {
        auto *p = new QThreadPool(QCoreApplication::instance());
        p->setMaxThreadCount(kImageThreads);
        p->setExpiryTimeout(5000);
        return p;
    }();
    return pool;
}

class Job : public QRunnable {
public:
    Job(std::function<void()> work, Pool pool, JobId id) : m_work(std::move(work)), m_pool(pool), m_id(id) {}

    void run() override
    {
        if (m_pool == Pool::Image) {
            QMutexLocker guard(&g_lock);
            g_queuedImages.remove(m_id);
        }
        m_work();
    }

private:
    std::function<void()> m_work;
    Pool m_pool;
    JobId m_id;
};

}  // namespace

namespace detail {

JobId submit(std::function<void()> work, Pool pool, int priority)
{
    JobId id = 0;
    Job *job = nullptr;
    {
        QMutexLocker guard(&g_lock);
        id = g_nextId++;
        job = new Job(std::move(work), pool, id);  // autoDelete: the pool deletes it after run()
        if (pool == Pool::Image)
            g_queuedImages.insert(id, job);
    }
    (pool == Pool::Image ? imagePool() : QThreadPool::globalInstance())->start(job, priority);
    return id;
}

void deliver(std::function<void()> callback)
{
    // Posted to the application, which outlives every context; the callback checks its context
    // on the GUI thread, where nothing can delete it in between.
    if (QCoreApplication *app = QCoreApplication::instance())
        QMetaObject::invokeMethod(app, std::move(callback), Qt::QueuedConnection);
}

}  // namespace detail

void clearImageQueue()
{
    QMutexLocker guard(&g_lock);
    for (auto it = g_queuedImages.begin(); it != g_queuedImages.end();) {
        // tryTake only succeeds on what hasn't started, and a job that has started needs this
        // lock to leave the table, so the pointer is valid here.
        if (imagePool()->tryTake(it.value())) {
            delete it.value();
            it = g_queuedImages.erase(it);
        } else {
            ++it;
        }
    }
}

void promote(JobId job, int priority)
{
    QMutexLocker guard(&g_lock);
    const auto it = g_queuedImages.constFind(job);
    if (it != g_queuedImages.constEnd() && imagePool()->tryTake(it.value()))
        imagePool()->start(it.value(), priority);
}

bool shutdown(int timeoutMs)
{
    clearImageQueue();
    QThreadPool::globalInstance()->clear();
    const bool images = imagePool()->waitForDone(timeoutMs);
    const bool global = QThreadPool::globalInstance()->waitForDone(timeoutMs);
    return images && global;
}

}  // namespace workers
