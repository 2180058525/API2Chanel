/// Beacon Feishu Group Chat listener. App ID and App Secret are one acquisition group.

function ListenerUI(mode_create)
{
    let labelAppID = form.create_label("App ID:");
    let textAppID = form.create_textline("");
    textAppID.setEnabled(mode_create);

    let labelAppSecret = form.create_label("App Secret:");
    let textAppSecret = form.create_textline("");
    textAppSecret.setEnabled(mode_create);

    let labelPoll = form.create_label("Poll interval (seconds):");
    let spinPoll = form.create_spin();
    spinPoll.setRange(3, 60);
    spinPoll.setValue(5);

    let labelTimeout = form.create_label("Receive timeout (seconds):");
    let spinTimeout = form.create_spin();
    spinTimeout.setRange(600, 3600);
    spinTimeout.setValue(600);

    let layout = form.create_gridlayout();
    layout.addWidget(labelAppID, 0, 0, 1, 1);
    layout.addWidget(textAppID, 0, 1, 1, 2);
    layout.addWidget(labelAppSecret, 1, 0, 1, 1);
    layout.addWidget(textAppSecret, 1, 1, 1, 2);
    layout.addWidget(labelPoll, 2, 0, 1, 1);
    layout.addWidget(spinPoll, 2, 1, 1, 2);
    layout.addWidget(labelTimeout, 3, 0, 1, 1);
    layout.addWidget(spinTimeout, 3, 1, 1, 2);
    let container = form.create_container();
    container.put("app_id", textAppID);
    container.put("app_secret", textAppSecret);
    container.put("poll_interval_sec", spinPoll);
    container.put("recv_timeout_sec", spinTimeout);
    let panel = form.create_panel();
    panel.setLayout(layout);
    return { ui_panel: panel, ui_container: container, ui_height: 330, ui_width: 600 };
}
