/// Beacon Google Drive listener

function ListenerUI(mode_create)
{
    // OAUTH2 CREDENTIALS
    let labelRefreshToken = form.create_label("Refresh Token:");
    let textRefreshToken = form.create_textline("");
    textRefreshToken.setEnabled(mode_create);
    textRefreshToken.setPlaceholder("Paste your Google OAuth2 refresh token here");

    let labelClientID = form.create_label("Client ID:");
    let textClientID = form.create_textline("");
    textClientID.setEnabled(mode_create);
    textClientID.setPlaceholder("Google OAuth2 Client ID");

    let labelClientSecret = form.create_label("Client Secret:");
    let textClientSecret = form.create_textline("");
    textClientSecret.setEnabled(mode_create);
    textClientSecret.setPlaceholder("Google OAuth2 Client Secret");

    // POLLING CONFIGURATION
    let labelPollInterval = form.create_label("Poll Interval (seconds):");
    let spinPollInterval = form.create_spin();
    spinPollInterval.setRange(1, 60);
    spinPollInterval.setValue(3);

    let labelChunkSize = form.create_label("Chunk Size (KiB):");
    let spinChunkSize = form.create_spin();
    spinChunkSize.setRange(64, 102400);
    spinChunkSize.setValue(102400);

    let labelRecvTimeout = form.create_label("Receive Timeout (seconds):");
    let spinRecvTimeout = form.create_spin();
    spinRecvTimeout.setRange(30, 600);
    spinRecvTimeout.setValue(180);

    let labelEncryptKey = form.create_label("Encryption key:");
    let textlineEncryptKey = form.create_textline(ax.random_string(32, "hex"));
    textlineEncryptKey.setEnabled(mode_create);
    let buttonEncryptKey = form.create_button("Generate");
    buttonEncryptKey.setEnabled(mode_create);

    form.connect(buttonEncryptKey, "clicked", function() {
        textlineEncryptKey.setText(ax.random_string(32, "hex"));
    });

    // LAYOUT
    let layout = form.create_gridlayout();
    layout.addWidget(labelRefreshToken,   0, 0, 1, 1);
    layout.addWidget(textRefreshToken,    0, 1, 1, 2);
    layout.addWidget(labelClientID,       1, 0, 1, 1);
    layout.addWidget(textClientID,        1, 1, 1, 2);
    layout.addWidget(labelClientSecret,   2, 0, 1, 1);
    layout.addWidget(textClientSecret,    2, 1, 1, 2);
    layout.addWidget(labelPollInterval,   4, 0, 1, 1);
    layout.addWidget(spinPollInterval,    4, 1, 1, 2);
    layout.addWidget(labelChunkSize,      5, 0, 1, 1);
    layout.addWidget(spinChunkSize,       5, 1, 1, 2);
    layout.addWidget(labelRecvTimeout,    6, 0, 1, 1);
    layout.addWidget(spinRecvTimeout,     6, 1, 1, 2);
    layout.addWidget(labelEncryptKey,     7, 0, 1, 1);
    layout.addWidget(textlineEncryptKey,  7, 1, 1, 1);
    layout.addWidget(buttonEncryptKey,    7, 2, 1, 1);

    let panel = form.create_panel();
    panel.setLayout(layout);

    // CONTAINER — bind config keys to widgets
    let container = form.create_container();
    container.put("refresh_token",      textRefreshToken);
    container.put("client_id",          textClientID);
    container.put("client_secret",      textClientSecret);
    container.put("poll_interval_sec",  spinPollInterval);
    container.put("chunk_size_kib",     spinChunkSize);
    container.put("recv_timeout_sec",   spinRecvTimeout);
    container.put("encrypt_key",        textlineEncryptKey);

    // PARSE CONFIG — backfill existing config in edit mode
    if (mode_create === false) {
        let conf = ax.parse_listener_config();
        textRefreshToken.setText(conf.refresh_token);
        textClientID.setText(conf.client_id);
        textClientSecret.setText(conf.client_secret);
        spinPollInterval.setValue(conf.poll_interval_sec);
        spinChunkSize.setValue(conf.chunk_size_kib);
        spinRecvTimeout.setValue(conf.recv_timeout_sec);
        textlineEncryptKey.setText(conf.encrypt_key);
    }

    return {
        ui_panel: panel,
        ui_container: container,
        ui_height: 450,
        ui_width: 600
    }
}
