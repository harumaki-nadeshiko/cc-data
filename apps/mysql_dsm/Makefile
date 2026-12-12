CXX ?= g++
CXXFLAGS ?= -O2 -g -std=c++17 -Wall -Wextra -Werror -pthread
CPPFLAGS += -I/usr/include/mariadb
LDLIBS += -lmariadb -pthread
OUT ?= ../../build/mysql_dsm

all: $(OUT)/mysql_dsm
$(OUT)/mysql_dsm: main.cc transport.hh sql.hh journal.hh ../dsm/dsm.h ../dsm/platform.h
	@test -e /.dockerenv || (echo 'Docker-only build required'; exit 1)
	mkdir -p $(OUT)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) main.cc -o $@ $(LDLIBS)
test: $(OUT)/mysql_dsm
	@test -e /.dockerenv || (echo 'Docker-only test required'; exit 1)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) journal_test.cc -o $(OUT)/journal_test -pthread
	$(OUT)/journal_test
.PHONY: all test
