#pragma once
// Blocking work on pooled threads, results back on the GUI
// thread.
//
// runAsync(context, fn, onResult, onError) runs fn() on a pool thread and delivers its value
// (or the exception it threw) on the GUI thread. If context has been destroyed by then, the
// callback is dropped. Keep fn free of widgets; touch them only in the callbacks.

#include <QCoreApplication>
#include <QObject>
#include <QPointer>

#include <exception>
#include <functional>
#include <memory>
#include <type_traits>

namespace workers {

enum class Pool {
    Default,
    Image,  // logos get their own bounded pool, so they can never delay API calls
};

using JobId = quint64;

namespace detail {
JobId submit(std::function<void()> work, Pool pool, int priority);
void deliver(std::function<void()> callback);  // to the GUI thread
}  // namespace detail

// A higher priority starts before every queued job of a lower one (FIFO among equals).
template <class Fn, class OnResult, class OnError>
JobId runAsync(QObject *context, Fn fn, OnResult onResult, OnError onError, Pool pool = Pool::Default, int priority = 0)
{
    using R = std::invoke_result_t<Fn &>;
    QPointer<QObject> guard(context);
    return detail::submit(
        [guard, fn = std::move(fn), onResult = std::move(onResult), onError = std::move(onError)]() mutable {
            try {
                if constexpr (std::is_void_v<R>) {
                    fn();
                    detail::deliver([guard, onResult] {
                        if (guard)
                            onResult();
                    });
                } else {
                    auto value = std::make_shared<R>(fn());
                    detail::deliver([guard, onResult, value] {
                        if (guard)
                            onResult(std::move(*value));
                    });
                }
            } catch (...) {
                const std::exception_ptr error = std::current_exception();
                detail::deliver([guard, onError, error] {
                    if (guard)
                        onError(error);
                });
            }
        },
        pool, priority);
}

// Drop queued (not yet started) image fetches, on a category switch and at shutdown. In-flight
// fetches finish; their results are dropped by the callers' generation checks.
void clearImageQueue();

// Move a still-queued image job up to priority. A job that started or finished is left alone.
void promote(JobId job, int priority);

// Stops queued work and waits up to timeoutMs for what's running. True if everything ended.
bool shutdown(int timeoutMs);

}  // namespace workers
