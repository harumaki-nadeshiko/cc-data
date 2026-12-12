#pragma once
#include <filesystem>
#include <fstream>
#include <map>
#include <sstream>
#include <fcntl.h>
#include <sys/file.h>
#include <unistd.h>

namespace p5 {
inline uint64_t checksum(const std::string &s) {
    uint64_t h = 14695981039346656037ULL;
    for (unsigned char c : s) { h ^= c; h *= 1099511628211ULL; }
    return h;
}
struct Record { uint64_t tx, mask; char decision = 0; bool done = false; };
class Journal {
    int fd_;
  public:
    explicit Journal(const std::string &path) {
        fd_ = open(path.c_str(), O_CREAT | O_RDWR | O_APPEND, 0600);
        if (fd_ < 0) throw std::runtime_error("open decision journal");
#ifdef P5_SE
        // P3 implements F_SETLK, not flock. POSIX locks are process-scoped;
        // the combined SE guest assigns exactly one coordinator to each lane.
        struct flock lock{};
        lock.l_type = F_WRLCK; lock.l_whence = SEEK_SET;
        if (fcntl(fd_, F_SETLK, &lock)) throw std::runtime_error("coordinator lane already owned");
#else
        if (flock(fd_, LOCK_EX | LOCK_NB)) throw std::runtime_error("coordinator lane already owned");
#endif
        int dir = open(std::filesystem::path(path).parent_path().c_str(), O_DIRECTORY | O_RDONLY);
        if (dir < 0 || fsync(dir)) throw std::runtime_error("fsync journal directory");
        close(dir);
    }
    ~Journal() { close(fd_); }
    void append(char op, uint64_t tx, uint64_t mask) {
        std::string body = std::string(1, op) + " " + std::to_string(tx) + " " + std::to_string(mask);
        std::string line = body + " " + std::to_string(checksum(body)) + "\n";
        size_t off = 0;
        while (off < line.size()) {
            ssize_t n = write(fd_, line.data() + off, line.size() - off);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) throw std::runtime_error("write journal");
            off += n;
        }
        if (fsync(fd_)) throw std::runtime_error("fsync decision journal");
    }
    std::map<uint64_t, Record> scan() {
        if (lseek(fd_, 0, SEEK_SET) < 0) throw std::runtime_error("journal seek");
        std::string data;
        char buf[4096];
        for (;;) {
            ssize_t n = read(fd_, buf, sizeof(buf));
            if (n < 0 && errno == EINTR) continue;
            if (n < 0) throw std::runtime_error("journal read");
            if (!n) break;
            data.append(buf, n);
        }
        std::map<uint64_t, Record> records;
        size_t off = 0;
        while (off < data.size()) {
            auto end = data.find('\n', off);
            if (end == std::string::npos) {
                // Only a torn, unterminated suffix may be discarded. Complete bad records fail closed.
                if (ftruncate(fd_, off) || fsync(fd_)) throw std::runtime_error("truncate torn journal");
                break;
            }
            std::string line = data.substr(off, end - off);
            auto split = line.rfind(' ');
            char op; uint64_t tx, mask, sum;
            std::istringstream in(line);
            std::string extra;
            if (!(in >> op >> tx >> mask >> sum) || (in >> extra) ||
                split == std::string::npos || checksum(line.substr(0, split)) != sum)
                throw std::runtime_error("corrupt decision journal");
            if (op == 'B') {
                if (!mask || !records.emplace(tx, Record{tx, mask, 0, false}).second)
                    throw std::runtime_error("duplicate/invalid journal BEGIN");
            } else {
                auto it = records.find(tx);
                if (it == records.end() || it->second.mask != mask || it->second.done)
                    throw std::runtime_error("journal state order");
                auto &r = it->second;
                if (op == 'F' && r.decision) r.done = true;
                else if ((op == 'C' || op == 'A') && !r.decision) r.decision = op;
                else throw std::runtime_error("journal contradictory decision");
            }
            off = end + 1;
        }
        return records;
    }
};
} // namespace p5
