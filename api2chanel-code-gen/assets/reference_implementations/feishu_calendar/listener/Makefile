.PHONY: all clean linux

PLUGIN_NAME := listener_beacon_feishu_cal
OUTPUT_DIR := dist

all: linux

linux:
	@echo "[*] Building $(PLUGIN_NAME) for Linux..."
	@mkdir -p $(OUTPUT_DIR)
	@GOEXPERIMENT=jsonv2,greenteagc GOOS=linux GOARCH=amd64 go build -buildmode=plugin -buildvcs=false -ldflags="-s -w" -o $(OUTPUT_DIR)/$(PLUGIN_NAME).so .
	@cp config.yaml $(OUTPUT_DIR)/
	@cp ax_config.axs $(OUTPUT_DIR)/
	@echo "[+] Linux plugin built: $(OUTPUT_DIR)/$(PLUGIN_NAME).so"

clean:
	@rm -rf $(OUTPUT_DIR)
	@echo "[+] Cleaned build artifacts"