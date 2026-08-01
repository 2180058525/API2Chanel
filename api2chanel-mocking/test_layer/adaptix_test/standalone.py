from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .workspace import (
    WorkspaceError,
    discover_generated,
    load_json_file,
    read_listener_metadata,
    repo_root_from_here,
    run_cmd,
    safe_name,
    test_layer_root_from_here,
)


HARNESS_GO = r'''
package main

import (
	"encoding/base64"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"plugin"
	"sort"
	"time"

	adaptix "github.com/Adaptix-Framework/axc2"
)

type FakeTeamserver struct {
	Agents       map[string]adaptix.AgentData
	Processed    map[string][][]byte
	Ticks        []map[string]string
	Hosted       []byte
	ExtenderData map[string]map[string][]byte
	AgentPlugin  adaptix.PluginAgent
	AgentExt     adaptix.ExtenderAgent
	TaskCommand  string
	TaskQueued   bool
	TaskTarget   int
	TasksQueued  int
	NextTaskAt   time.Time
	TaskUpdates  []adaptix.TaskData
	TaskUpdateIDs map[string]bool
	ProcessErrors []string
}

func NewFakeTeamserver(hosted []byte) *FakeTeamserver {
	return &FakeTeamserver{
		Agents:       map[string]adaptix.AgentData{},
		Processed:    map[string][][]byte{},
		Ticks:        []map[string]string{},
		Hosted:       hosted,
		ExtenderData: map[string]map[string][]byte{},
		TaskUpdateIDs: map[string]bool{},
	}
}

func (ts *FakeTeamserver) TsAgentIsExists(agentId string) bool {
	_, ok := ts.Agents[agentId]
	return ok
}

func (ts *FakeTeamserver) TsAgentCreate(agentCrc string, agentId string, beat []byte, listenerName string, externalIP string, async bool) (adaptix.AgentData, error) {
	var agent adaptix.AgentData
	if ts.AgentPlugin != nil {
		parsed, ext, err := ts.AgentPlugin.CreateAgent(beat)
		if err != nil {
			return agent, err
		}
		agent = parsed
		if ts.AgentExt == nil {
			ts.AgentExt = ext
		}
	} else {
		agent = adaptix.AgentData{
			Crc:        agentCrc,
			Id:         agentId,
			Name:       "standalone",
			SessionKey: []byte("0123456789abcdef"),
		}
	}
	agent.Crc = agentCrc
	agent.Id = agentId
	agent.Name = "standalone"
	agent.Listener = listenerName
	agent.ExternalIP = externalIP
	agent.Async = async
	if agent.ACP == 0 {
		agent.ACP = 65001
	}
	if agent.OemCP == 0 {
		agent.OemCP = 65001
	}
	agent.LastTick = int(time.Now().Unix())
	ts.Agents[agentId] = agent
	return agent, nil
}

func (ts *FakeTeamserver) TsAgentProcessData(agentId string, bodyData []byte) error {
	ts.Processed[agentId] = append(ts.Processed[agentId], append([]byte(nil), bodyData...))
	if ts.AgentExt != nil {
		agent, ok := ts.Agents[agentId]
		if !ok {
			return fmt.Errorf("agent %s not found for ProcessData", agentId)
		}
		decrypted, err := ts.AgentExt.Decrypt(bodyData, agent.SessionKey)
		if err != nil {
			ts.ProcessErrors = append(ts.ProcessErrors, "decrypt: "+err.Error())
			return err
		}
		if err := ts.AgentExt.ProcessData(agent, decrypted); err != nil {
			ts.ProcessErrors = append(ts.ProcessErrors, "process: "+err.Error())
			return err
		}
	}
	return nil
}

func (ts *FakeTeamserver) TsAgentSetTick(agentId string, listenerName string) error {
	ts.Ticks = append(ts.Ticks, map[string]string{"agent_id": agentId, "listener": listenerName})
	return nil
}

func (ts *FakeTeamserver) TsAgentGetHostedAll(agentId string, maxDataSize int) ([]byte, error) {
	if ts.AgentExt != nil && ts.TaskCommand != "" && ts.TasksQueued < ts.TaskTarget {
		if ts.TasksQueued > 0 {
			if len(ts.TaskUpdateIDs) < ts.TasksQueued || time.Now().Before(ts.NextTaskAt) {
				return []byte{}, nil
			}
		}
		agent, ok := ts.Agents[agentId]
		if !ok {
			return nil, fmt.Errorf("agent %s not found for task generation", agentId)
		}
		task, _, err := ts.AgentExt.CreateCommand(agent, map[string]any{
			"command": ts.TaskCommand,
			"message": fmt.Sprintf("e2e codec task %d", ts.TasksQueued+1),
		})
		if err != nil {
			return nil, err
		}
		task.TaskId = fmt.Sprintf("%08x", 0x11112222+ts.TasksQueued)
		task.AgentId = agentId
		task.CommandLine = ts.TaskCommand
		packed, err := ts.AgentExt.PackTasks(agent, []adaptix.TaskData{task})
		if err != nil {
			return nil, err
		}
		encrypted, err := ts.AgentExt.Encrypt(packed, agent.SessionKey)
		if err != nil {
			return nil, err
		}
		ts.TasksQueued++
		ts.TaskQueued = ts.TasksQueued > 0
		return encrypted, nil
	}
	if len(ts.Hosted) == 0 {
		return []byte{}, nil
	}
	if maxDataSize > 0 && len(ts.Hosted) > maxDataSize {
		out := append([]byte(nil), ts.Hosted[:maxDataSize]...)
		ts.Hosted = ts.Hosted[maxDataSize:]
		return out, nil
	}
	out := append([]byte(nil), ts.Hosted...)
	ts.Hosted = nil
	return out, nil
}

func (ts *FakeTeamserver) TsExtenderDataSave(extenderName string, key string, value []byte) error {
	if ts.ExtenderData[extenderName] == nil {
		ts.ExtenderData[extenderName] = map[string][]byte{}
	}
	ts.ExtenderData[extenderName][key] = append([]byte(nil), value...)
	return nil
}

func (ts *FakeTeamserver) TsExtenderDataLoad(extenderName string, key string) ([]byte, error) {
	if ts.ExtenderData[extenderName] == nil {
		return nil, fmt.Errorf("extender data not found")
	}
	value, ok := ts.ExtenderData[extenderName][key]
	if !ok {
		return nil, fmt.Errorf("extender data key not found")
	}
	return append([]byte(nil), value...), nil
}

func (ts *FakeTeamserver) TsExtenderDataDelete(extenderName string, key string) error {
	if ts.ExtenderData[extenderName] != nil {
		delete(ts.ExtenderData[extenderName], key)
	}
	return nil
}

func (ts *FakeTeamserver) TsExtenderDataKeys(extenderName string) ([]string, error) {
	var keys []string
	for key := range ts.ExtenderData[extenderName] {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	return keys, nil
}

func (ts *FakeTeamserver) TsExtenderDataDeleteAll(extenderName string) error {
	delete(ts.ExtenderData, extenderName)
	return nil
}

func (ts *FakeTeamserver) TsListenerInteralHandler(watermark string, data []byte) (string, error) {
	return "", nil
}
func (ts *FakeTeamserver) TsAgentUpdateData(newAgentData adaptix.AgentData) error {
	ts.Agents[newAgentData.Id] = newAgentData
	return nil
}
func (ts *FakeTeamserver) TsAgentTerminate(agentId string, terminateTaskId string) error { return nil }
func (ts *FakeTeamserver) TsAgentUpdateDataPartial(agentId string, updateData interface{}) error {
	return nil
}
func (ts *FakeTeamserver) TsAgentBuildExecute(builderId string, workingDir string, program string, args ...string) error {
	return nil
}
func (ts *FakeTeamserver) TsAgentBuildLog(builderId string, status int, message string) error { return nil }
func (ts *FakeTeamserver) TsAgentConsoleOutput(agentId string, messageType int, message string, clearText string, store bool) {
}
func (ts *FakeTeamserver) TsPivotCreate(pivotId string, pAgentId string, chAgentId string, pivotName string, isRestore bool) error {
	return nil
}
func (ts *FakeTeamserver) TsGetPivotInfoByName(pivotName string) (string, string, string) { return "", "", "" }
func (ts *FakeTeamserver) TsGetPivotInfoById(pivotId string) (string, string, string) { return "", "", "" }
func (ts *FakeTeamserver) TsPivotDelete(pivotId string) error { return nil }
func (ts *FakeTeamserver) TsTaskCreate(agentId string, cmdline string, client string, taskData adaptix.TaskData) {
}
func (ts *FakeTeamserver) TsTaskUpdate(agentId string, data adaptix.TaskData) {
	ts.TaskUpdates = append(ts.TaskUpdates, data)
	if data.TaskId == "" || ts.TaskUpdateIDs[data.TaskId] {
		return
	}
	ts.TaskUpdateIDs[data.TaskId] = true
	if len(ts.TaskUpdateIDs) == 1 {
		// Keep the second task unavailable long enough for the agent to enter one
		// genuine no-output Sleep cycle. This catches seconds/milliseconds bugs.
		ts.NextTaskAt = time.Now().Add(3 * time.Second)
	}
}
func (ts *FakeTeamserver) TsTaskGetAvailableAll(agentId string, availableSize int) ([]adaptix.TaskData, error) {
	return nil, nil
}
func (ts *FakeTeamserver) TsDownloadAdd(agentId string, fileId string, fileName string, fileSize int64) error {
	return nil
}
func (ts *FakeTeamserver) TsDownloadUpdate(fileId string, state int, data []byte) error { return nil }
func (ts *FakeTeamserver) TsDownloadClose(fileId string, reason int) error { return nil }
func (ts *FakeTeamserver) TsDownloadSave(agentId string, fileId string, filename string, content []byte) error {
	return nil
}
func (ts *FakeTeamserver) TsScreenshotAdd(agentId string, Note string, Content []byte) error { return nil }
func (ts *FakeTeamserver) TsClientGuiDisksWindows(taskData adaptix.TaskData, drives []adaptix.ListingDrivesDataWin) {
}
func (ts *FakeTeamserver) TsClientGuiFilesStatus(taskData adaptix.TaskData) {}
func (ts *FakeTeamserver) TsClientGuiFilesWindows(taskData adaptix.TaskData, path string, files []adaptix.ListingFileDataWin) {
}
func (ts *FakeTeamserver) TsClientGuiFilesUnix(taskData adaptix.TaskData, path string, files []adaptix.ListingFileDataUnix) {
}
func (ts *FakeTeamserver) TsClientGuiProcessWindows(taskData adaptix.TaskData, process []adaptix.ListingProcessDataWin) {
}
func (ts *FakeTeamserver) TsClientGuiProcessUnix(taskData adaptix.TaskData, process []adaptix.ListingProcessDataUnix) {
}
func (ts *FakeTeamserver) TsTunnelStart(TunnelId string) (string, error) { return "", nil }
func (ts *FakeTeamserver) TsTunnelCreateSocks4(AgentId string, Info string, Lhost string, Lport int) (string, error) {
	return "", nil
}
func (ts *FakeTeamserver) TsTunnelCreateSocks5(AgentId string, Info string, Lhost string, Lport int, UseAuth bool, Username string, Password string) (string, error) {
	return "", nil
}
func (ts *FakeTeamserver) TsTunnelCreateLportfwd(AgentId string, Info string, Lhost string, Lport int, Thost string, Tport int) (string, error) {
	return "", nil
}
func (ts *FakeTeamserver) TsTunnelCreateRportfwd(AgentId string, Info string, Lport int, Thost string, Tport int) (string, error) {
	return "", nil
}
func (ts *FakeTeamserver) TsTunnelUpdateRportfwd(tunnelId int, result bool) (string, string, error) {
	return "", "", nil
}
func (ts *FakeTeamserver) TsTunnelStopSocks(AgentId string, Port int) {}
func (ts *FakeTeamserver) TsTunnelStopLportfwd(AgentId string, Port int) {}
func (ts *FakeTeamserver) TsTunnelStopRportfwd(AgentId string, Port int) {}
func (ts *FakeTeamserver) TsTunnelConnectionClose(channelId int, writeOnly bool) {}
func (ts *FakeTeamserver) TsTunnelConnectionHalt(channelId int, errorCode byte) {}
func (ts *FakeTeamserver) TsTunnelConnectionResume(AgentId string, channelId int, ioDirect bool) {}
func (ts *FakeTeamserver) TsTunnelConnectionData(channelId int, data []byte) {}
func (ts *FakeTeamserver) TsTunnelConnectionAccept(tunnelId int, channelId int) {}
func (ts *FakeTeamserver) TsTunnelPause(channelId int) {}
func (ts *FakeTeamserver) TsTunnelResume(channelId int) {}
func (ts *FakeTeamserver) TsTerminalConnExists(terminalId string) bool { return false }
func (ts *FakeTeamserver) TsTerminalGetPipe(AgentId string, terminalId string) (*io.PipeReader, *io.PipeWriter, error) {
	return nil, nil, fmt.Errorf("terminal not available in standalone harness")
}
func (ts *FakeTeamserver) TsTerminalConnResume(agentId string, terminalId string, ioDirect bool) {}
func (ts *FakeTeamserver) TsTerminalConnData(terminalId string, data []byte) {}
func (ts *FakeTeamserver) TsTerminalConnClose(terminalId string, status string) error { return nil }
func (ts *FakeTeamserver) TsConvertCpToUTF8(input string, codePage int) string { return input }
func (ts *FakeTeamserver) TsConvertUTF8toCp(input string, codePage int) string { return input }
func (ts *FakeTeamserver) TsWin32Error(errorCode uint) string {
	return fmt.Sprintf("win32 error %d", errorCode)
}

func mustRead(path string) []byte {
	content, err := os.ReadFile(path)
	if err != nil {
		panic(err)
	}
	return content
}

func main() {
	pluginPath := flag.String("plugin", "", "listener plugin .so")
	moduleDir := flag.String("module-dir", "", "listener module directory")
	listenerDir := flag.String("listener-dir", "", "listener data directory")
	listenerName := flag.String("name", "standalone_listener", "listener instance name")
	configPath := flag.String("config", "", "listener config JSON")
	startListener := flag.Bool("start", false, "call listener.Start()")
	holdSeconds := flag.Int("hold-seconds", 0, "seconds to keep a started listener alive before Stop")
	profileOut := flag.String("profile-out", "", "write listener profile bytes to this file")
	hostedB64 := flag.String("hosted-b64", "", "fake hosted task bytes returned once by TsAgentGetHostedAll")
	agentPluginPath := flag.String("agent-plugin", "", "agent_beacon.so for true task codec assertions")
	agentModuleDir := flag.String("agent-module-dir", "", "agent module dist directory")
	taskCodecCommand := flag.String("task-codec-command", "", "beacon command to encode/decode through the channel")
	flag.Parse()

	if *pluginPath == "" || *moduleDir == "" || *listenerDir == "" {
		fmt.Fprintln(os.Stderr, "-plugin, -module-dir, and -listener-dir are required")
		os.Exit(2)
	}

	var hosted []byte
	if *hostedB64 != "" {
		var err error
		hosted, err = base64.StdEncoding.DecodeString(*hostedB64)
		if err != nil {
			fmt.Fprintln(os.Stderr, "invalid -hosted-b64:", err)
			os.Exit(2)
		}
	}

	ts := NewFakeTeamserver(hosted)
	if *agentPluginPath != "" {
		if *agentModuleDir == "" || *taskCodecCommand == "" {
			fmt.Fprintln(os.Stderr, "-agent-module-dir and -task-codec-command are required with -agent-plugin")
			os.Exit(2)
		}
		agentPlug, err := plugin.Open(*agentPluginPath)
		if err != nil {
			fmt.Fprintln(os.Stderr, "agent plugin open:", err)
			os.Exit(1)
		}
		agentSym, err := agentPlug.Lookup("InitPlugin")
		if err != nil {
			fmt.Fprintln(os.Stderr, "lookup agent InitPlugin:", err)
			os.Exit(1)
		}
		initAgentPlugin, ok := agentSym.(func(any, string, string) adaptix.PluginAgent)
		if !ok {
			fmt.Fprintln(os.Stderr, "agent InitPlugin has unexpected signature")
			os.Exit(1)
		}
		agentPlugin := initAgentPlugin(ts, *agentModuleDir, "be4c0149")
		ts.AgentPlugin = agentPlugin
		ts.AgentExt = agentPlugin.GetExtender()
		ts.TaskCommand = *taskCodecCommand
		ts.TaskTarget = 2
	}
	plug, err := plugin.Open(*pluginPath)
	if err != nil {
		fmt.Fprintln(os.Stderr, "plugin open:", err)
		os.Exit(1)
	}
	sym, err := plug.Lookup("InitPlugin")
	if err != nil {
		fmt.Fprintln(os.Stderr, "lookup InitPlugin:", err)
		os.Exit(1)
	}
	initPlugin, ok := sym.(func(any, string, string) adaptix.PluginListener)
	if !ok {
		fmt.Fprintln(os.Stderr, "InitPlugin has unexpected signature")
		os.Exit(1)
	}

	if err := os.MkdirAll(*listenerDir, 0o755); err != nil {
		fmt.Fprintln(os.Stderr, "mkdir listener-dir:", err)
		os.Exit(1)
	}

	result := map[string]any{
		"loaded":      true,
		"plugin":      *pluginPath,
		"module_dir":  *moduleDir,
		"listenerDir": *listenerDir,
	}
	pl := initPlugin(ts, *moduleDir, *listenerDir)

	if *configPath != "" {
		config := string(mustRead(*configPath))
		ext, listenerData, customData, err := pl.Create(*listenerName, config, nil)
		if err != nil {
			fmt.Fprintln(os.Stderr, "listener create:", err)
			os.Exit(1)
		}
		result["created"] = true
		result["listener_data"] = listenerData
		result["custom_data_b64"] = base64.StdEncoding.EncodeToString(customData)

		profile, err := ext.GetProfile()
		if err != nil {
			fmt.Fprintln(os.Stderr, "listener get profile:", err)
			os.Exit(1)
		}
		result["profile_size"] = len(profile)
		if *profileOut != "" {
			if err := os.MkdirAll(filepath.Dir(*profileOut), 0o755); err != nil {
				fmt.Fprintln(os.Stderr, "mkdir profile-out:", err)
				os.Exit(1)
			}
			if err := os.WriteFile(*profileOut, profile, 0o600); err != nil {
				fmt.Fprintln(os.Stderr, "write profile-out:", err)
				os.Exit(1)
			}
			result["profile_out"] = *profileOut
		}

		if *startListener {
			if err := ext.Start(); err != nil {
				fmt.Fprintln(os.Stderr, "listener start:", err)
				os.Exit(1)
			}
			result["started"] = true
			if *holdSeconds > 0 {
				time.Sleep(time.Duration(*holdSeconds) * time.Second)
			}
			if err := ext.Stop(); err != nil {
				fmt.Fprintln(os.Stderr, "listener stop:", err)
				os.Exit(1)
			}
			result["stopped"] = true
		}
	}

	result["fake_teamserver"] = map[string]any{
		"agents":        ts.Agents,
		"processed":     ts.Processed,
		"ticks":         ts.Ticks,
		"extender_data": ts.ExtenderData,
		"task_queued":   ts.TaskQueued,
		"tasks_queued":  ts.TasksQueued,
		"task_target":   ts.TaskTarget,
		"task_updates":  ts.TaskUpdates,
		"task_update_ids": ts.TaskUpdateIDs,
		"process_errors": ts.ProcessErrors,
	}
	encoded, _ := json.MarshalIndent(result, "", "  ")
	fmt.Println(string(encoded))
}
'''


AGENT_HARNESS_GO = r'''
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"os/exec"
	"plugin"

	adaptix "github.com/Adaptix-Framework/axc2"
)

type BuildLog struct {
	Status  int    `json:"status"`
	Message string `json:"message"`
}

type FakeAgentTeamserver struct {
	Logs []BuildLog
}

func (ts *FakeAgentTeamserver) TsListenerInteralHandler(watermark string, data []byte) (string, error) {
	return "", nil
}
func (ts *FakeAgentTeamserver) TsAgentProcessData(agentId string, bodyData []byte) error { return nil }
func (ts *FakeAgentTeamserver) TsAgentUpdateData(newAgentData adaptix.AgentData) error { return nil }
func (ts *FakeAgentTeamserver) TsAgentTerminate(agentId string, terminateTaskId string) error { return nil }
func (ts *FakeAgentTeamserver) TsAgentUpdateDataPartial(agentId string, updateData interface{}) error {
	return nil
}
func (ts *FakeAgentTeamserver) TsAgentBuildExecute(builderId string, workingDir string, program string, args ...string) error {
	cmd := exec.Command(program, args...)
	cmd.Dir = workingDir
	output, err := cmd.CombinedOutput()
	if len(output) > 0 {
		ts.Logs = append(ts.Logs, BuildLog{Status: 0, Message: string(output)})
	}
	if err != nil {
		return fmt.Errorf("%v: %s", err, string(output))
	}
	return nil
}
func (ts *FakeAgentTeamserver) TsAgentBuildLog(builderId string, status int, message string) error {
	ts.Logs = append(ts.Logs, BuildLog{Status: status, Message: message})
	return nil
}
func (ts *FakeAgentTeamserver) TsAgentConsoleOutput(agentId string, messageType int, message string, clearText string, store bool) {
}
func (ts *FakeAgentTeamserver) TsPivotCreate(pivotId string, pAgentId string, chAgentId string, pivotName string, isRestore bool) error {
	return nil
}
func (ts *FakeAgentTeamserver) TsGetPivotInfoByName(pivotName string) (string, string, string) {
	return "", "", ""
}
func (ts *FakeAgentTeamserver) TsGetPivotInfoById(pivotId string) (string, string, string) {
	return "", "", ""
}
func (ts *FakeAgentTeamserver) TsPivotDelete(pivotId string) error { return nil }
func (ts *FakeAgentTeamserver) TsTaskCreate(agentId string, cmdline string, client string, taskData adaptix.TaskData) {
}
func (ts *FakeAgentTeamserver) TsTaskUpdate(agentId string, data adaptix.TaskData) {}
func (ts *FakeAgentTeamserver) TsTaskGetAvailableAll(agentId string, availableSize int) ([]adaptix.TaskData, error) {
	return nil, nil
}
func (ts *FakeAgentTeamserver) TsDownloadAdd(agentId string, fileId string, fileName string, fileSize int64) error {
	return nil
}
func (ts *FakeAgentTeamserver) TsDownloadUpdate(fileId string, state int, data []byte) error {
	return nil
}
func (ts *FakeAgentTeamserver) TsDownloadClose(fileId string, reason int) error { return nil }
func (ts *FakeAgentTeamserver) TsDownloadSave(agentId string, fileId string, filename string, content []byte) error {
	return nil
}
func (ts *FakeAgentTeamserver) TsScreenshotAdd(agentId string, Note string, Content []byte) error {
	return nil
}
func (ts *FakeAgentTeamserver) TsClientGuiDisksWindows(taskData adaptix.TaskData, drives []adaptix.ListingDrivesDataWin) {
}
func (ts *FakeAgentTeamserver) TsClientGuiFilesStatus(taskData adaptix.TaskData) {}
func (ts *FakeAgentTeamserver) TsClientGuiFilesWindows(taskData adaptix.TaskData, path string, files []adaptix.ListingFileDataWin) {
}
func (ts *FakeAgentTeamserver) TsClientGuiFilesUnix(taskData adaptix.TaskData, path string, files []adaptix.ListingFileDataUnix) {
}
func (ts *FakeAgentTeamserver) TsClientGuiProcessWindows(taskData adaptix.TaskData, process []adaptix.ListingProcessDataWin) {
}
func (ts *FakeAgentTeamserver) TsClientGuiProcessUnix(taskData adaptix.TaskData, process []adaptix.ListingProcessDataUnix) {
}
func (ts *FakeAgentTeamserver) TsTunnelStart(TunnelId string) (string, error) { return "", nil }
func (ts *FakeAgentTeamserver) TsTunnelCreateSocks4(AgentId string, Info string, Lhost string, Lport int) (string, error) {
	return "", nil
}
func (ts *FakeAgentTeamserver) TsTunnelCreateSocks5(AgentId string, Info string, Lhost string, Lport int, UseAuth bool, Username string, Password string) (string, error) {
	return "", nil
}
func (ts *FakeAgentTeamserver) TsTunnelCreateLportfwd(AgentId string, Info string, Lhost string, Lport int, Thost string, Tport int) (string, error) {
	return "", nil
}
func (ts *FakeAgentTeamserver) TsTunnelCreateRportfwd(AgentId string, Info string, Lport int, Thost string, Tport int) (string, error) {
	return "", nil
}
func (ts *FakeAgentTeamserver) TsTunnelUpdateRportfwd(tunnelId int, result bool) (string, string, error) {
	return "", "", nil
}
func (ts *FakeAgentTeamserver) TsTunnelStopSocks(AgentId string, Port int) {}
func (ts *FakeAgentTeamserver) TsTunnelStopLportfwd(AgentId string, Port int) {}
func (ts *FakeAgentTeamserver) TsTunnelStopRportfwd(AgentId string, Port int) {}
func (ts *FakeAgentTeamserver) TsTunnelConnectionClose(channelId int, writeOnly bool) {}
func (ts *FakeAgentTeamserver) TsTunnelConnectionHalt(channelId int, errorCode byte) {}
func (ts *FakeAgentTeamserver) TsTunnelConnectionResume(AgentId string, channelId int, ioDirect bool) {
}
func (ts *FakeAgentTeamserver) TsTunnelConnectionData(channelId int, data []byte) {}
func (ts *FakeAgentTeamserver) TsTunnelConnectionAccept(tunnelId int, channelId int) {}
func (ts *FakeAgentTeamserver) TsTunnelPause(channelId int) {}
func (ts *FakeAgentTeamserver) TsTunnelResume(channelId int) {}
func (ts *FakeAgentTeamserver) TsTerminalConnExists(terminalId string) bool { return false }
func (ts *FakeAgentTeamserver) TsTerminalGetPipe(AgentId string, terminalId string) (*io.PipeReader, *io.PipeWriter, error) {
	return nil, nil, fmt.Errorf("terminal not available in standalone harness")
}
func (ts *FakeAgentTeamserver) TsTerminalConnResume(agentId string, terminalId string, ioDirect bool) {
}
func (ts *FakeAgentTeamserver) TsTerminalConnData(terminalId string, data []byte) {}
func (ts *FakeAgentTeamserver) TsTerminalConnClose(terminalId string, status string) error { return nil }
func (ts *FakeAgentTeamserver) TsConvertCpToUTF8(input string, codePage int) string { return input }
func (ts *FakeAgentTeamserver) TsConvertUTF8toCp(input string, codePage int) string { return input }
func (ts *FakeAgentTeamserver) TsWin32Error(errorCode uint) string {
	return fmt.Sprintf("win32 error %d", errorCode)
}

func mustRead(path string) []byte {
	content, err := os.ReadFile(path)
	if err != nil {
		panic(err)
	}
	return content
}

func main() {
	pluginPath := flag.String("plugin", "", "agent_beacon.so")
	moduleDir := flag.String("module-dir", "", "agent module dist directory")
	agentConfigPath := flag.String("agent-config", "", "agent config JSON")
	listenerProfilePath := flag.String("listener-profile", "", "listener profile JSON bytes")
	listenerWatermark := flag.String("listener-watermark", "a1b2c3d4", "listener watermark hex")
	agentWatermark := flag.String("agent-watermark", "be4c0149", "agent watermark hex")
	outputDir := flag.String("output-dir", "", "directory for generated payload")
	flag.Parse()

	if *pluginPath == "" || *moduleDir == "" || *agentConfigPath == "" || *listenerProfilePath == "" || *outputDir == "" {
		fmt.Fprintln(os.Stderr, "-plugin, -module-dir, -agent-config, -listener-profile, and -output-dir are required")
		os.Exit(2)
	}

	ts := &FakeAgentTeamserver{}
	plug, err := plugin.Open(*pluginPath)
	if err != nil {
		fmt.Fprintln(os.Stderr, "plugin open:", err)
		os.Exit(1)
	}
	sym, err := plug.Lookup("InitPlugin")
	if err != nil {
		fmt.Fprintln(os.Stderr, "lookup InitPlugin:", err)
		os.Exit(1)
	}
	initPlugin, ok := sym.(func(any, string, string) adaptix.PluginAgent)
	if !ok {
		fmt.Fprintln(os.Stderr, "InitPlugin has unexpected signature")
		os.Exit(1)
	}

	pl := initPlugin(ts, *moduleDir, *agentWatermark)
	profile := adaptix.BuildProfile{
		BuilderId:   "standalone",
		AgentConfig: string(mustRead(*agentConfigPath)),
		ListenerProfiles: []adaptix.TransportProfile{{
			Watermark: *listenerWatermark,
			Profile:   mustRead(*listenerProfilePath),
		}},
	}

	agentProfiles, err := pl.GenerateProfiles(profile)
	if err != nil {
		fmt.Fprintln(os.Stderr, "GenerateProfiles:", err)
		os.Exit(1)
	}
	payload, filename, err := pl.BuildPayload(profile, agentProfiles)
	if err != nil {
		fmt.Fprintln(os.Stderr, "BuildPayload:", err)
		os.Exit(1)
	}
	if err := os.MkdirAll(*outputDir, 0o755); err != nil {
		fmt.Fprintln(os.Stderr, "mkdir output:", err)
		os.Exit(1)
	}
	outputPath := *outputDir + string(os.PathSeparator) + filename
	if err := os.WriteFile(outputPath, payload, 0o700); err != nil {
		fmt.Fprintln(os.Stderr, "write payload:", err)
		os.Exit(1)
	}

	result := map[string]any{
		"generated":           true,
		"filename":            filename,
		"output_path":         outputPath,
		"payload_size":        len(payload),
		"agent_profile_count": len(agentProfiles),
		"logs":                ts.Logs,
	}
	encoded, _ := json.MarshalIndent(result, "", "  ")
	fmt.Println(string(encoded))
}
'''


def build_listener(listener_source: Path, output_dir: Path, e2e_mock_port: int = 0) -> Path:
    listener_build = output_dir / "listener" / listener_source.name
    if listener_build.exists():
        shutil.rmtree(listener_build)
    shutil.copytree(listener_source, listener_build, ignore=shutil.ignore_patterns("dist"))
    if (listener_build / "go.mod").exists():
        run_cmd(["go", "mod", "tidy"], listener_build, timeout=300)
    env: dict[str, str] = {}
    if e2e_mock_port:
        env["LLMCC_E2E_MOCK_PORT"] = str(e2e_mock_port)
    run_cmd(["make"], listener_build, timeout=600, env=env)
    dist = listener_build / "dist"
    plugins = sorted(dist.glob("*.so"))
    if len(plugins) != 1:
        raise WorkspaceError(f"expected one listener .so in {dist}, got {len(plugins)}")
    return plugins[0]


def compile_connector(run_dir: Path, connector_cpp: Path, output_dir: Path) -> dict[str, Any]:
    script = test_layer_root_from_here() / "assets" / "cpp_compile_stub" / "compile_connector.sh"
    if not script.exists():
        script = test_layer_root_from_here().parent / "assets" / "cpp_compile_stub" / "compile_connector.sh"
    if not script.exists():
        raise WorkspaceError(f"standalone connector stub compiler not found: {script}")
    adaptix_root = repo_root_from_here() / "LLM_CC" / "AdaptixC2"
    env = os.environ.copy()
    env["LLMCC_ADAPTIX_ROOT"] = str(adaptix_root)
    commands = [
        [str(script), str(connector_cpp)],
        [str(script), "--framework", str(connector_cpp)],
    ]
    completed_runs = [
        subprocess.run(
            command,
            cwd=run_dir,
            env=env,
            text=True,
            capture_output=True,
            timeout=180,
            check=False,
        )
        for command in commands
    ]
    report = {
        "commands": commands,
        "returncode": next(
            (item.returncode for item in completed_runs if item.returncode != 0),
            0,
        ),
        "checks": [
            {
                "mode": mode,
                "returncode": item.returncode,
                "stdout": item.stdout[-6000:],
                "stderr": item.stderr[-6000:],
            }
            for mode, item in zip(("stub", "framework"), completed_runs)
        ],
    }
    (output_dir / "connector_compile.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if report["returncode"] != 0:
        raise WorkspaceError(f"connector standalone compile failed; see {output_dir / 'connector_compile.json'}")
    return report


def write_harness(harness_dir: Path) -> Path:
    harness_dir.mkdir(parents=True, exist_ok=True)
    (harness_dir / "go.mod").write_text(
        "module llmcc_standalone_harness\n\n"
        "go 1.25.4\n\n"
        "require github.com/Adaptix-Framework/axc2 v1.2.0\n",
        encoding="utf-8",
    )
    source = harness_dir / "main.go"
    source.write_text(HARNESS_GO, encoding="utf-8")
    run_cmd(["go", "mod", "tidy"], harness_dir, timeout=300)
    return source


def write_agent_harness(harness_dir: Path) -> Path:
    harness_dir.mkdir(parents=True, exist_ok=True)
    (harness_dir / "go.mod").write_text(
        "module llmcc_standalone_agent_harness\n\n"
        "go 1.25.4\n\n"
        "require github.com/Adaptix-Framework/axc2 v1.2.0\n",
        encoding="utf-8",
    )
    source = harness_dir / "main.go"
    source.write_text(AGENT_HARNESS_GO, encoding="utf-8")
    run_cmd(["go", "mod", "tidy"], harness_dir, timeout=300)
    return source


def run_listener_harness(
    work_dir: Path,
    plugin_path: Path,
    module_dir: Path,
    listener_name: str,
    config_path: Path | None,
    start_listener: bool,
    hold_seconds: int,
    hosted_b64: str,
    agent_plugin: Path | None = None,
    agent_module_dir: Path | None = None,
    task_codec_command: str = "",
) -> dict[str, Any]:
    harness_dir = work_dir / "harness"
    write_harness(harness_dir)
    listener_data_dir = work_dir / "listener_data"
    profile_out = work_dir / "listener_profile.json"
    cmd = [
        "go",
        "run",
        ".",
        "-plugin",
        str(plugin_path),
        "-module-dir",
        str(module_dir),
        "-listener-dir",
        str(listener_data_dir),
        "-name",
        listener_name,
        "-profile-out",
        str(profile_out),
        "-hold-seconds",
        str(hold_seconds),
    ]
    if config_path is not None:
        cmd.extend(["-config", str(config_path)])
    if start_listener:
        cmd.append("-start")
    if hosted_b64:
        cmd.extend(["-hosted-b64", hosted_b64])
    if agent_plugin is not None:
        if agent_module_dir is None or not task_codec_command:
            raise WorkspaceError("agent_plugin requires agent_module_dir and task_codec_command")
        cmd.extend([
            "-agent-plugin",
            str(agent_plugin),
            "-agent-module-dir",
            str(agent_module_dir),
            "-task-codec-command",
            task_codec_command,
        ])
    env = os.environ.copy()
    env.setdefault("GOPROXY", "https://proxy.golang.org,direct")
    env.setdefault("GOSUMDB", "sum.golang.org")
    env.setdefault("GOTOOLCHAIN", "local")
    env["GOEXPERIMENT"] = env.get("GOEXPERIMENT", "jsonv2,greenteagc")
    completed = subprocess.run(
        cmd,
        cwd=harness_dir,
        env=env,
        text=True,
        capture_output=True,
        timeout=max(120, hold_seconds + 120),
        check=False,
    )
    decoder = json.JSONDecoder()
    for index, char in enumerate(completed.stdout):
        if char != "{":
            continue
        try:
            parsed, end = decoder.raw_decode(completed.stdout[index:])
        except json.JSONDecodeError:
            continue
        if completed.stdout[index + end :].strip() == "":
            if not isinstance(parsed, dict):
                break
            # Preserve the structured result and exact child status so the
            # caller can report either success or failure without replacing
            # the listener's output with WorkspaceError.
            parsed["_harness_returncode"] = completed.returncode
            return parsed
    if completed.returncode != 0:
        raise WorkspaceError(
            "command failed without a terminal JSON object\n"
            f"cwd: {harness_dir}\n"
            f"cmd: {' '.join(cmd)}\n"
            f"returncode: {completed.returncode}\n"
            f"stdout:\n{completed.stdout[-6000:]}\n"
            f"stderr:\n{completed.stderr[-6000:]}"
        )
    raise WorkspaceError(f"listener harness returned non-JSON output:\n{completed.stdout}")


def build_agent_resources(
    work_dir: Path,
    connector_files: list[Path],
    listener_source: Path,
    e2e_mock_port: int = 0,
) -> Path:
    repo = repo_root_from_here()
    asset = repo / "LLM_CC" / "AdaptixC2" / "AdaptixServer" / "extenders" / "beacon_agent"
    if not asset.exists():
        raise WorkspaceError(
            "current Adaptix beacon_agent source is missing: "
            f"{asset}; tests must not build against a stale vendored framework copy"
        )
    agent_build = work_dir / "agent_builder"
    if agent_build.exists():
        shutil.rmtree(agent_build)
    shutil.copytree(asset, agent_build, ignore=shutil.ignore_patterns("dist", "objects_*"))

    beacon_src = agent_build / "src_beacon" / "beacon"
    for existing in list(beacon_src.glob("Connector*.h")) + list(beacon_src.glob("Connector*.cpp")):
        if existing.name != "Connector.h":
            existing.unlink()
    for connector in connector_files:
        shutil.copy2(connector, beacon_src / connector.name)

    listener_meta_dir = agent_build / listener_source.name
    listener_meta_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(listener_source / "config.yaml", listener_meta_dir / "config.yaml")

    if (agent_build / "go.mod").exists():
        run_cmd(["go", "mod", "tidy"], agent_build, timeout=300)

    dist = agent_build / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    for name in ["config.yaml", "ax_config.axs"]:
        shutil.copy2(agent_build / name, dist / name)

    env = os.environ.copy()
    env.setdefault("GOPROXY", "https://proxy.golang.org,direct")
    env.setdefault("GOSUMDB", "sum.golang.org")
    env.setdefault("GOTOOLCHAIN", "local")
    env["GOEXPERIMENT"] = env.get("GOEXPERIMENT", "jsonv2,greenteagc")
    run_cmd(
        [
            "go",
            "build",
            "-buildmode=plugin",
            "-ldflags=-s -w",
            "-o",
            "./dist/agent_beacon.so",
            "pl_main.go",
            "pl_packer.go",
            "pl_utils.go",
            "pl_sideloading.go",
        ],
        agent_build,
        timeout=300,
        env=env,
    )
    make_command = ["make", "x64"]
    if e2e_mock_port:
        compiler = os.environ.get("CXX_X64", "x86_64-w64-mingw32-g++")
        make_command.append(
            f"CXX_X64={compiler} -DLLMCC_E2E_MOCK_PORT={e2e_mock_port}"
        )
    run_cmd(make_command, agent_build / "src_beacon", timeout=900)

    for object_dir in sorted((agent_build / "src_beacon").glob("objects_*")):
        if object_dir.is_dir():
            target = dist / object_dir.name
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(object_dir, target)

    if not (dist / "agent_beacon.so").exists():
        raise WorkspaceError(f"agent builder did not produce agent_beacon.so in {dist}")
    return dist


def run_agent_build_harness(
    work_dir: Path,
    agent_dist: Path,
    listener_profile: Path,
    agent_config: Path,
    listener_watermark: str,
    agent_watermark: str,
) -> dict[str, Any]:
    harness_dir = work_dir / "agent_harness"
    write_agent_harness(harness_dir)
    output_dir = work_dir / "agents"
    cmd = [
        "go",
        "run",
        ".",
        "-plugin",
        str(agent_dist / "agent_beacon.so"),
        "-module-dir",
        str(agent_dist),
        "-agent-config",
        str(agent_config),
        "-listener-profile",
        str(listener_profile),
        "-listener-watermark",
        listener_watermark,
        "-agent-watermark",
        agent_watermark,
        "-output-dir",
        str(output_dir),
    ]
    env = os.environ.copy()
    env.setdefault("GOPROXY", "https://proxy.golang.org,direct")
    env.setdefault("GOSUMDB", "sum.golang.org")
    env.setdefault("GOTOOLCHAIN", "local")
    env["GOEXPERIMENT"] = env.get("GOEXPERIMENT", "jsonv2,greenteagc")
    completed = subprocess.run(
        cmd,
        cwd=harness_dir,
        env=env,
        text=True,
        capture_output=True,
        timeout=600,
        check=False,
    )
    if completed.returncode != 0:
        raise WorkspaceError(
            "agent build harness failed\n"
            f"cwd: {harness_dir}\n"
            f"cmd: {' '.join(cmd)}\n"
            f"stdout:\n{completed.stdout[-6000:]}\n"
            f"stderr:\n{completed.stderr[-6000:]}"
        )
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise WorkspaceError(f"agent harness returned non-JSON output:\n{completed.stdout}") from exc


def standalone_run(
    run_dir: Path,
    listener_config: Path | None = None,
    work_name: str | None = None,
    listener_name: str | None = None,
    start_listener: bool = False,
    hold_seconds: int = 0,
    hosted_b64: str = "",
    skip_listener: bool = False,
    skip_connector: bool = False,
    generate_agent: bool = False,
    agent_config_path: Path | None = None,
    listener_watermark: str = "a1b2c3d4",
    agent_watermark: str = "be4c0149",
    agent_plugin: Path | None = None,
    agent_module_dir: Path | None = None,
    task_codec_command: str = "",
    e2e_mock_port: int = 0,
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    if e2e_mock_port < 0 or e2e_mock_port > 65535:
        raise WorkspaceError("e2e_mock_port must be 0 or a TCP port in the range 1..65535")
    listener_source, connector_files = discover_generated(run_dir, None, None)
    metadata_name, protocol = read_listener_metadata(listener_source)
    connector_cpp = next((path for path in connector_files if path.suffix == ".cpp"), None)
    if connector_cpp is None:
        raise WorkspaceError("generated agent directory does not contain ConnectorXxx.cpp")

    work_dir = test_layer_root_from_here() / "work" / safe_name(work_name or run_dir.name) / "standalone"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True)

    result: dict[str, Any] = {
        "ok": True,
        "mode": "standalone",
        "run_dir": str(run_dir),
        "work_dir": str(work_dir),
        "listener_module": str(listener_source),
        "listener_name": metadata_name,
        "listener_protocol": protocol,
        "connector_cpp": str(connector_cpp),
    }

    if not skip_connector:
        result["connector_stub_compile"] = compile_connector(run_dir, connector_cpp, work_dir)

    listener_profile_path: Path | None = None
    if not skip_listener:
        plugin_path = build_listener(
            listener_source,
            work_dir / "build",
            e2e_mock_port=e2e_mock_port,
        )
        result["listener_plugin"] = str(plugin_path)
        config_copy: Path | None = None
        if listener_config is not None:
            config = load_json_file(listener_config)
            config_copy = work_dir / "listener_config.json"
            config_copy.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
        harness_result = run_listener_harness(
            work_dir=work_dir,
            plugin_path=plugin_path,
            module_dir=plugin_path.parent,
            listener_name=listener_name or f"standalone_{protocol}",
            config_path=config_copy,
            start_listener=start_listener,
            hold_seconds=hold_seconds,
            hosted_b64=hosted_b64,
            agent_plugin=agent_plugin,
            agent_module_dir=agent_module_dir,
            task_codec_command=task_codec_command,
        )
        result["listener_harness"] = harness_result
        harness_returncode = harness_result.get("_harness_returncode", 0)
        if (
            isinstance(harness_returncode, int)
            and not isinstance(harness_returncode, bool)
            and harness_returncode != 0
        ):
            result["_command_returncode"] = harness_returncode
        profile_out = harness_result.get("profile_out")
        if isinstance(profile_out, str) and profile_out:
            listener_profile_path = Path(profile_out)

    if generate_agent:
        if listener_profile_path is None or not listener_profile_path.exists():
            raise WorkspaceError("--generate-agent requires --listener-config so listener GetProfile can produce a profile")
        from .workspace import default_agent_config

        agent_config = load_json_file(agent_config_path, default_agent_config())
        if str(agent_config.get("arch", "x64")).lower() != "x64":
            raise WorkspaceError("standalone --generate-agent currently supports x64 only; set agent config arch to x64")
        agent_config["arch"] = "x64"
        agent_config_copy = work_dir / "agent_config.json"
        agent_config_copy.write_text(json.dumps(agent_config, indent=2, ensure_ascii=False), encoding="utf-8")
        agent_dist = build_agent_resources(
            work_dir,
            connector_files,
            listener_source,
            e2e_mock_port=e2e_mock_port,
        )
        result["agent_builder_dist"] = str(agent_dist)
        result["agent_build"] = run_agent_build_harness(
            work_dir=work_dir,
            agent_dist=agent_dist,
            listener_profile=listener_profile_path,
            agent_config=agent_config_copy,
            listener_watermark=listener_watermark,
            agent_watermark=agent_watermark,
        )

    return result
