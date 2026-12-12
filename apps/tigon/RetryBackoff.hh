#pragma once
#include <cstdint>

namespace tigon_dsm {
// Scheduling randomness is not transaction-input randomness. In particular,
// restoring a transaction's seed after abort must not restore its next delay.
class RetryBackoff {
    uint64_t state_;
  public:
    RetryBackoff(uint64_t node,uint64_t worker)
        : state_(0x9e3779b97f4a7c15ULL ^ ((node+1)*0xbf58476d1ce4e5b9ULL) ^
                 ((worker+1)*0x94d049bb133111ebULL)) {}
    uint64_t delay(uint64_t maximum) {
        state_+=0x9e3779b97f4a7c15ULL;
        uint64_t z=state_;
        z=(z^(z>>30))*0xbf58476d1ce4e5b9ULL;
        z=(z^(z>>27))*0x94d049bb133111ebULL;
        z^=z>>31;
        return maximum==UINT64_MAX ? z:z%(maximum+1);
    }
};
}
