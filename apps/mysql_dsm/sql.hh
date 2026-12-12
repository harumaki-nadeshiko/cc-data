#pragma once
#include <mysql.h>
#include <stdexcept>
#include <string>
#include <vector>

using Rows = std::vector<std::vector<std::string>>;
struct SqlError : std::runtime_error {
    unsigned code;
    SqlError(unsigned c, const std::string &s) : std::runtime_error(s), code(c) {}
};
class Sql {
    MYSQL *db_ = nullptr;
  public:
    explicit Sql(const std::string &socket) {
#ifdef P5_SE
        // Only AF_UNIX is used: initialize the connector port once to avoid
        // irrelevant services/NSS probing. C++ static initialization is thread-safe.
        static const bool port_set = [] { mysql_port = 3306; return true; }();
        (void)port_set;
#endif
        db_ = mysql_init(nullptr);
        if (!db_) throw std::runtime_error("mysql_init");
        unsigned timeout = 30;
        mysql_options(db_, MYSQL_OPT_CONNECT_TIMEOUT, &timeout);
        mysql_options(db_, MYSQL_OPT_READ_TIMEOUT, &timeout);
        mysql_options(db_, MYSQL_OPT_WRITE_TIMEOUT, &timeout);
        if (!mysql_real_connect(db_, nullptr, "root", "", nullptr, 0,
                                socket.c_str(), 0)) {
            std::string error = mysql_error(db_);
            mysql_close(db_); db_ = nullptr;
            throw std::runtime_error("connect " + socket + ": " + error);
        }
    }
    ~Sql() { if (db_) mysql_close(db_); }
    Sql(const Sql &) = delete;
    Rows query(const std::string &q) {
        if (mysql_real_query(db_, q.data(), q.size()))
            throw SqlError(mysql_errno(db_), q + ": " + mysql_error(db_));
        MYSQL_RES *res = mysql_store_result(db_);
        if (!res) {
            if (mysql_field_count(db_)) throw std::runtime_error(mysql_error(db_));
            return {};
        }
        Rows rows;
        while (auto row = mysql_fetch_row(res)) {
            auto lengths = mysql_fetch_lengths(res);
            std::vector<std::string> fields;
            for (unsigned i = 0; i < mysql_num_fields(res); ++i)
                fields.emplace_back(row[i] ? std::string(row[i], lengths[i]) : "NULL");
            rows.push_back(std::move(fields));
        }
        mysql_free_result(res);
        return rows;
    }
    uint64_t affected() const { return mysql_affected_rows(db_); }
};
