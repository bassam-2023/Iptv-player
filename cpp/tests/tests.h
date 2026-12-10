#pragma once

#include <QObject>

#include <functional>
#include <memory>
#include <vector>

using TestFactory = std::function<std::unique_ptr<QObject>()>;

inline std::vector<TestFactory> &testFactories()
{
    static std::vector<TestFactory> factories;
    return factories;
}

template <class T>
struct RegisterTest {
    RegisterTest()
    {
        testFactories().push_back([] { return std::make_unique<T>(); });
    }
};
