CXX ?= g++
ifeq ($(wildcard /.dockerenv),)
$(error Build and tests must run inside Docker ubcc-dev:ubuntu20.04)
endif
ROOT := ../..
OUT := $(ROOT)/build/dsm
FLAGS := -std=c++17 -O2 -g -Wall -Wextra -Werror -I$(ROOT) -pthread

.PHONY: all test sanitize arm
all: $(OUT)/tests
$(OUT):
	mkdir -p $@
$(OUT)/tests: tests.cc dsm.h platform.h $(ROOT)/configs/DsmSegment.hh | $(OUT)
	$(CXX) $(FLAGS) tests.cc $(ROOT)/protocol/NodeAddressMap.cc -o $@
test: all
	$(OUT)/tests
sanitize: | $(OUT)
	$(CXX) $(FLAGS) -O1 -fsanitize=address,undefined tests.cc $(ROOT)/protocol/NodeAddressMap.cc -o $(OUT)/tests-sanitize
	$(OUT)/tests-sanitize
arm: | $(OUT)
	aarch64-linux-gnu-g++ $(FLAGS) -march=armv8-a -mno-outline-atomics -static smoke.cc -o $(OUT)/smoke.elf
