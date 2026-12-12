#ifndef SE_TEST_THREAD_CONTEXT_HH
#define SE_TEST_THREAD_CONTEXT_HH
namespace gem5 {
class ThreadContext {
  public:
    unsigned activations=0, suspensions=0;
    void activate() { ++activations; }
    void suspend() { ++suspensions; }
};
}
#endif
