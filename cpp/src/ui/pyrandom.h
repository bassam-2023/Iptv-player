#pragma once
// Python's random.Random(seed).random(), bit for bit: the Mersenne Twister with CPython's seeding. The poster
// art draws its stars and ridges from it, and a poster must look the same as in the Python app.

#include <array>
#include <cstdint>

class PyRandom {
public:
    explicit PyRandom(uint32_t seed)
    {
        // init_by_array with a one-word key, as CPython seeds from an integer below 2^32.
        initGenrand(19650218u);
        const uint32_t key[] = {seed};
        constexpr int keyLength = 1;
        int i = 1;
        int j = 0;
        for (int k = N; k > 0; --k) {
            m_state[i] = (m_state[i] ^ ((m_state[i - 1] ^ (m_state[i - 1] >> 30)) * 1664525u)) + key[j] + static_cast<uint32_t>(j);
            ++i;
            ++j;
            if (i >= N) {
                m_state[0] = m_state[N - 1];
                i = 1;
            }
            if (j >= keyLength)
                j = 0;
        }
        for (int k = N - 1; k > 0; --k) {
            m_state[i] = (m_state[i] ^ ((m_state[i - 1] ^ (m_state[i - 1] >> 30)) * 1566083941u)) - static_cast<uint32_t>(i);
            ++i;
            if (i >= N) {
                m_state[0] = m_state[N - 1];
                i = 1;
            }
        }
        m_state[0] = 0x80000000u;
        m_index = N;
    }

    double random()
    {
        const uint32_t a = next() >> 5;
        const uint32_t b = next() >> 6;
        return (a * 67108864.0 + b) * (1.0 / 9007199254740992.0);
    }

private:
    static constexpr int N = 624;
    static constexpr int M = 397;

    void initGenrand(uint32_t s)
    {
        m_state[0] = s;
        for (int i = 1; i < N; ++i)
            m_state[i] = 1812433253u * (m_state[i - 1] ^ (m_state[i - 1] >> 30)) + static_cast<uint32_t>(i);
        m_index = N;
    }

    uint32_t next()
    {
        if (m_index >= N) {
            for (int k = 0; k < N; ++k) {
                const uint32_t y = (m_state[k] & 0x80000000u) | (m_state[(k + 1) % N] & 0x7FFFFFFFu);
                m_state[k] = m_state[(k + M) % N] ^ (y >> 1) ^ ((y & 1u) ? 0x9908B0DFu : 0u);
            }
            m_index = 0;
        }
        uint32_t y = m_state[m_index++];
        y ^= y >> 11;
        y ^= (y << 7) & 0x9D2C5680u;
        y ^= (y << 15) & 0xEFC60000u;
        y ^= y >> 18;
        return y;
    }

    std::array<uint32_t, N> m_state{};
    int m_index = N;
};
