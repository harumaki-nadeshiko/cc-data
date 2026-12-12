ifeq ($(wildcard /.dockerenv),)
$(error Docker ubcc-dev:ubuntu20.04 required)
endif
ROOT := ../..
OUT := $(ROOT)/build/tigon
SRC := $(OUT)/source
FLAGS := -std=c++17 -O1 -g -pthread -I$(ROOT) -I$(SRC) -Iupstream/dependencies/cxlalloc -include unistd.h -include array -include algorithm -include gflags/gflags.h
MISC = $(shell find $(SRC)/common $(SRC)/protocol/Pasha $(SRC)/protocol/TwoPLPasha $(SRC)/protocol/SundialPasha $(SRC)/core -name '*.cpp')
.PHONY: prepare native components arm epoch arm-bench
prepare:
	python3 prepare.py
native: prepare
	$(MAKE) $(OUT)/bench_ycsb $(OUT)/bench_tpcc
$(OUT)/bench_%: prepare.py platform.h platform.cc
	g++ $(FLAGS) $(SRC)/bench_$*.cpp $(MISC) platform.cc -lglog -lgflags -o $@
components: prepare
	g++ $(FLAGS) components.cc $(SRC)/common/CXLMemory.cpp $(SRC)/common/Time.cpp $(SRC)/common/btree_olc/BTreeOLC.cpp platform.cc -lglog -lgflags -o $(OUT)/components
arm: prepare
	aarch64-linux-gnu-g++ $(FLAGS) -march=armv8-a -mno-outline-atomics -static components.cc $(SRC)/common/CXLMemory.cpp $(SRC)/common/Time.cpp $(SRC)/common/btree_olc/BTreeOLC.cpp platform.cc -L$(OUT)/deps-arm/lib -I$(OUT)/deps-arm/include -lglog -lgflags -Wl,--whole-archive -lpthread -Wl,--no-whole-archive -o $(OUT)/components.elf
latch-probe: prepare
	aarch64-linux-gnu-g++ $(FLAGS) -DP6_CONCURRENT_LATCH -march=armv8-a -mno-outline-atomics -static components.cc $(SRC)/common/CXLMemory.cpp $(SRC)/common/Time.cpp $(SRC)/common/btree_olc/BTreeOLC.cpp platform.cc -L$(OUT)/deps-arm/lib -I$(OUT)/deps-arm/include -lglog -lgflags -Wl,--whole-archive -lpthread -Wl,--no-whole-archive -o $(OUT)/latch_probe.elf
metadata-test: prepare
	g++ $(FLAGS) metadata_test.cc platform.cc -lglog -lgflags -o $(OUT)/metadata_test
	TIGON_DSM_FILE=$(OUT)/metadata-test.bin $(OUT)/metadata_test
latch-stlr-baseline: prepare
	aarch64-linux-gnu-g++ $(FLAGS) -DP6_CONCURRENT_LATCH -DP6_METADATA_STLR_BASELINE -march=armv8-a -mno-outline-atomics -static components.cc $(SRC)/common/CXLMemory.cpp $(SRC)/common/Time.cpp $(SRC)/common/btree_olc/BTreeOLC.cpp platform.cc -L$(OUT)/deps-arm/lib -I$(OUT)/deps-arm/include -lglog -lgflags -Wl,--whole-archive -lpthread -Wl,--no-whole-archive -o $(OUT)/latch_stlr_baseline.elf
epoch: prepare
	g++ $(FLAGS) epoch_test.cc $(SRC)/common/Time.cpp -lglog -lgflags -o $(OUT)/epoch_test
	$(OUT)/epoch_test $(OUT)/epoch-component.wal
arm-bench: prepare
	$(MAKE) $(OUT)/bench_ycsb.elf $(OUT)/bench_tpcc.elf
init-probe: prepare
	aarch64-linux-gnu-g++ $(FLAGS) -march=armv8-a -mno-outline-atomics -static init_probe.cc $(MISC) platform.cc -L$(OUT)/deps-arm/lib -I$(OUT)/deps-arm/include -lglog -lgflags -Wl,--whole-archive -lpthread -Wl,--no-whole-archive -o $(OUT)/init_probe.elf
ring-probe: prepare
	aarch64-linux-gnu-g++ $(FLAGS) -march=armv8-a -mno-outline-atomics -static ring_probe.cc $(SRC)/common/CXLMemory.cpp platform.cc -L$(OUT)/deps-arm/lib -I$(OUT)/deps-arm/include -lglog -lgflags -Wl,--whole-archive -lpthread -Wl,--no-whole-archive -o $(OUT)/ring_probe.elf
ring-test: prepare
	g++ $(FLAGS) ring_native_test.cc $(SRC)/common/CXLMemory.cpp platform.cc -lglog -lgflags -o $(OUT)/ring_native_test
	TIGON_DSM_FILE=$(OUT)/ring-native.bin $(OUT)/ring_native_test
$(OUT)/bench_%.elf: prepare.py ring_overlay.py $(OUT)/overlay-manifest.json platform.h phase_markers.h platform.cc Makefile $(OUT)/deps-arm/lib/libglog.a $(OUT)/deps-arm/lib/libgflags.a
	aarch64-linux-gnu-g++ $(FLAGS) -march=armv8-a -mno-outline-atomics -static $(SRC)/bench_$*.cpp $(MISC) platform.cc -L$(OUT)/deps-arm/lib -I$(OUT)/deps-arm/include -lglog -lgflags -Wl,--whole-archive -lpthread -Wl,--no-whole-archive -o $@
