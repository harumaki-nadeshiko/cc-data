#include <thread>
#include <iostream>
#include <unistd.h>
#include <sys/syscall.h>
int main() {
    try {
        std::cout << "MAIN tid=" << syscall(SYS_gettid) << std::endl;
        std::thread outer([] {
            std::cout << "OUTER tid=" << syscall(SYS_gettid) << std::endl;
            std::thread a([] { std::cout << "A tid=" << syscall(SYS_gettid) << std::endl; });
            std::thread b([] { std::cout << "B tid=" << syscall(SYS_gettid) << std::endl; });
            try { a.join(); b.join(); }
            catch (const std::exception &e) { std::cerr << "JOIN: " << e.what() << std::endl; _exit(71); }
        });
        outer.join();
        std::cout << "THREAD PROBE PASS" << std::endl;
    } catch (const std::exception &e) { std::cerr << e.what() << std::endl; _exit(72); }
}
