.PHONY: all clean linux

PLUGIN_NAME := listener_beacon_feishugroupchat
OUTPUT_DIR := dist
LDFLAGS := -s -w
ifneq ($(strip $(LLMCC_E2E_MOCK_PORT)),)
LDFLAGS += -X main.llmccE2EMockPort=$(strip $(LLMCC_E2E_MOCK_PORT))
endif

all: linux

linux:
	@mkdir -p $(OUTPUT_DIR)
	@GOEXPERIMENT=jsonv2,greenteagc GOOS=linux GOARCH=amd64 go build -buildmode=plugin -buildvcs=false -ldflags="$(LDFLAGS)" -o $(OUTPUT_DIR)/$(PLUGIN_NAME).so .
	@cp config.yaml $(OUTPUT_DIR)/
	@cp ax_config.axs $(OUTPUT_DIR)/

clean:
	@rm -rf $(OUTPUT_DIR)
