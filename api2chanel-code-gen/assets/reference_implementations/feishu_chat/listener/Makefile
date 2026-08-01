.PHONY: all clean linux

PLUGIN_NAME := listener_beacon_feishu_chat
OUTPUT_DIR := dist

all: linux

linux:
	@mkdir -p $(OUTPUT_DIR)
	@GOEXPERIMENT=jsonv2,greenteagc GOOS=linux GOARCH=amd64 go build -buildmode=plugin -buildvcs=false -ldflags="-s -w" -o $(OUTPUT_DIR)/$(PLUGIN_NAME).so .
	@cp config.yaml $(OUTPUT_DIR)/
	@cp ax_config.axs $(OUTPUT_DIR)/

clean:
	@rm -rf $(OUTPUT_DIR)
