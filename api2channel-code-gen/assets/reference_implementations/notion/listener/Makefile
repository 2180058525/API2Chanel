PLUGIN_NAME := listener_beacon_notion
DIST := dist

.PHONY: all clean

all:
	mkdir -p $(DIST)
	GOEXPERIMENT=jsonv2,greenteagc go build -buildmode=plugin -o $(DIST)/$(PLUGIN_NAME).so .
	cp config.yaml ax_config.axs $(DIST)/

clean:
	rm -rf $(DIST)
