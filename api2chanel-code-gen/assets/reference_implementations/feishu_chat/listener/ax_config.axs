/// Beacon Feishu Chat listener. Only the single root credential set is operator supplied.

function ListenerUI(mode_create)
{
    let labelAppID = form.create_label("App ID:");
    let textAppID = form.create_textline("");
    textAppID.setEnabled(mode_create);

    let labelAppSecret = form.create_label("App Secret:");
    let textAppSecret = form.create_textline("");
    textAppSecret.setEnabled(mode_create);

    let labelPollInterval = form.create_label("Poll Interval (seconds):");
    let spinPollInterval = form.create_spin();
    spinPollInterval.setRange(3, 60);
    spinPollInterval.setValue(5);

    let labelRecvTimeout = form.create_label("Receive Timeout (seconds):");
    let spinRecvTimeout = form.create_spin();
    spinRecvTimeout.setRange(600, 3600);
    spinRecvTimeout.setValue(600);

    let labelEncryptKey = form.create_label("Encryption key:");
    let textEncryptKey = form.create_textline(ax.random_string(32, "hex"));
    textEncryptKey.setEnabled(mode_create);
    let buttonEncryptKey = form.create_button("Generate");
    buttonEncryptKey.setEnabled(mode_create);
    form.connect(buttonEncryptKey, "clicked", function() {
        textEncryptKey.setText(ax.random_string(32, "hex"));
    });

    let layout = form.create_gridlayout();
    layout.addWidget(labelAppID, 0, 0, 1, 1);
    layout.addWidget(textAppID, 0, 1, 1, 2);
    layout.addWidget(labelAppSecret, 1, 0, 1, 1);
    layout.addWidget(textAppSecret, 1, 1, 1, 2);
    layout.addWidget(labelPollInterval, 2, 0, 1, 1);
    layout.addWidget(spinPollInterval, 2, 1, 1, 2);
    layout.addWidget(labelRecvTimeout, 3, 0, 1, 1);
    layout.addWidget(spinRecvTimeout, 3, 1, 1, 2);
    layout.addWidget(labelEncryptKey, 4, 0, 1, 1);
    layout.addWidget(textEncryptKey, 4, 1, 1, 1);
    layout.addWidget(buttonEncryptKey, 4, 2, 1, 1);

    let panel = form.create_panel();
    panel.setLayout(layout);
    let container = form.create_container();
    container.put("app_id", textAppID);
    container.put("app_secret", textAppSecret);
    container.put("poll_interval_sec", spinPollInterval);
    container.put("recv_timeout_sec", spinRecvTimeout);
    container.put("encrypt_key", textEncryptKey);

    if (mode_create === false) {
        let conf = ax.parse_listener_config();
        textAppID.setText(conf.app_id);
        textAppSecret.setText(conf.app_secret);
        spinPollInterval.setValue(conf.poll_interval_sec);
        spinRecvTimeout.setValue(conf.recv_timeout_sec);
        textEncryptKey.setText(conf.encrypt_key);
    }
    return { ui_panel: panel, ui_container: container, ui_height: 330, ui_width: 600 };
}
