#include "transport.hh"
#include "journal.hh"
#include <cassert>
#include <iostream>

using namespace p5;
int main() {
    if (access("/.dockerenv", F_OK)) return 2;
    char name[] = "/tmp/p5-journal-XXXXXX";
    auto dir = mkdtemp(name);
    assert(dir);
    std::string path = std::string(dir) + "/decision.log";
    {
        Journal j(path);
        j.append('B', 1, 3);
        j.append('C', 1, 3);
        auto r = j.scan();
        assert(r.at(1).decision == 'C' && !r.at(1).done);
        bool excluded = false;
        try { Journal duplicate(path); } catch (const std::runtime_error &) { excluded = true; }
        assert(excluded);
    }
    {
        std::ofstream tail(path, std::ios::app);
        tail << "F 1 3"; // torn final ACK record, no newline/checksum
    }
    {
        Journal j(path);
        assert(!j.scan().at(1).done);
        j.append('F', 1, 3);
        assert(j.scan().at(1).done);
    }
    {
        std::ofstream corrupt(path, std::ios::app);
        corrupt << "B 2 3 0\n";
    }
    bool denied = false;
    try { Journal j(path); j.scan(); } catch (const std::runtime_error &) { denied = true; }
    assert(denied);
    std::filesystem::remove_all(dir);
    std::cout << "PASS journal durable decision/reopen, exclusive owner, torn suffix, corrupt-record rejection\n";
}
