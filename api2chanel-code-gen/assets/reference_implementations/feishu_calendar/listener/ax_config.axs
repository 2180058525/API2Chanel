/// Beacon Feishu Calendar listener

function ListenerUI(mode_create)
{
    // FEISHU APPLICATION CREDENTIALS
    let labelAppId = form.create_label("App ID:");
    let textAppId = form.create_textline("");
    textAppId.setEnabled(mode_create);
    textAppId.setPlaceholder("飞书自建应用的 App ID");

    let labelAppSecret = form.create_label("App Secret:");
    let textAppSecret = form.create_textline("");
    textAppSecret.setEnabled(mode_create);
    textAppSecret.setPlaceholder("飞书自建应用的 App Secret");

    // POLLING CONFIGURATION
    let labelPollInterval = form.create_label("轮询间隔 (秒):");
    let spinPollInterval = form.create_spin();
    spinPollInterval.setRange(3, 60);
    spinPollInterval.setValue(3);

    let labelMaxEventLength = form.create_label("最大 Event 描述长度:");
    let spinMaxEventLength = form.create_spin();
    spinMaxEventLength.setRange(1000, 40000);
    spinMaxEventLength.setValue(40000);

    let labelRecvTimeout = form.create_label("接收超时 (秒):");
    let spinRecvTimeout = form.create_spin();
    spinRecvTimeout.setRange(30, 600);
    spinRecvTimeout.setValue(180);

    let labelEncryptKey = form.create_label("加密密钥:");
    let textlineEncryptKey = form.create_textline(ax.random_string(32, "hex"));
    textlineEncryptKey.setEnabled(mode_create);
    let buttonEncryptKey = form.create_button("生成");
    buttonEncryptKey.setEnabled(mode_create);

    form.connect(buttonEncryptKey, "clicked", function() {
        textlineEncryptKey.setText(ax.random_string(32, "hex"));
    });

    // LAYOUT
    let layout = form.create_gridlayout();
    layout.addWidget(labelAppId,          0, 0, 1, 1);
    layout.addWidget(textAppId,           0, 1, 1, 2);
    layout.addWidget(labelAppSecret,      1, 0, 1, 1);
    layout.addWidget(textAppSecret,       1, 1, 1, 2);
    layout.addWidget(labelPollInterval,   2, 0, 1, 1);
    layout.addWidget(spinPollInterval,    2, 1, 1, 2);
    layout.addWidget(labelMaxEventLength, 3, 0, 1, 1);
    layout.addWidget(spinMaxEventLength,  3, 1, 1, 2);
    layout.addWidget(labelRecvTimeout,    4, 0, 1, 1);
    layout.addWidget(spinRecvTimeout,     4, 1, 1, 2);
    layout.addWidget(labelEncryptKey,     5, 0, 1, 1);
    layout.addWidget(textlineEncryptKey,  5, 1, 1, 1);
    layout.addWidget(buttonEncryptKey,    5, 2, 1, 1);

    let panel = form.create_panel();
    panel.setLayout(layout);

    // CONTAINER — bind config keys to widgets
    let container = form.create_container();
    container.put("app_id",             textAppId);
    container.put("app_secret",         textAppSecret);
    container.put("poll_interval_sec",  spinPollInterval);
    container.put("max_event_length",   spinMaxEventLength);
    container.put("recv_timeout_sec",   spinRecvTimeout);
    container.put("encrypt_key",        textlineEncryptKey);

    // PARSE CONFIG — backfill existing config in edit mode
    if (mode_create === false) {
        let conf = ax.parse_listener_config();
        textAppId.setText(conf.app_id);
        textAppSecret.setText(conf.app_secret);
        spinPollInterval.setValue(conf.poll_interval_sec);
        spinMaxEventLength.setValue(conf.max_event_length);
        spinRecvTimeout.setValue(conf.recv_timeout_sec);
        textlineEncryptKey.setText(conf.encrypt_key);
    }

    return {
        ui_panel: panel,
        ui_container: container,
        ui_height: 380,
        ui_width: 600
    }
}
