from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from contextlib import contextmanager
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
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"plugin"
	"sort"
	"sync"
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
	RegularTasksQueued int
	NextTaskAt   time.Time
	TaskUpdates  []adaptix.TaskData
	TaskUpdateIDs map[string]bool
	ProcessErrors []string
	TaskMu sync.Mutex
	HostedTasks map[string][]adaptix.TaskData
	RunningTasks map[string]map[string]adaptix.TaskData
	TaskLifecycle []map[string]any
	TaskDispatchBatches [][]string
	RegularTaskPreparing bool
	MultipartBytes int
	MultipartFixtureSizes []int
	MultipartFixtureIndex int
	MultipartFixturesCompleted int
	MultipartQueued bool
	MultipartStage string
	MultipartDeferredTask *adaptix.TaskData
	MultipartHelperTaskIDs map[string]bool
	MultipartUploadTaskID string
	MultipartCatTaskID string
	MultipartRmTaskID string
	MultipartDownloadData map[string][]byte
	MultipartPayload string
	MultipartPayloadSHA256 string
	MultipartRemotePath string
	AgentOutputDir string
	MultipartFilePath string
	MultipartFileVerified bool
	MultipartCatVerified bool
	MultipartResultVerified bool
	MultipartFailure string
}

func publishAgentBuildProgress(path string, stage string, buildErr error) {
	if path == "" {
		return
	}
	progress := map[string]any{"stage": stage}
	if buildErr != nil {
		progress["error"] = buildErr.Error()
	}
	data, err := json.Marshal(progress)
	if err != nil {
		return
	}
	if err = os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return
	}
	tmp := path + ".tmp"
	if err = os.WriteFile(tmp, data, 0o600); err == nil {
		_ = os.Rename(tmp, path)
	}
}

func NewFakeTeamserver(hosted []byte) *FakeTeamserver {
	return &FakeTeamserver{
		Agents:       map[string]adaptix.AgentData{},
		Processed:    map[string][][]byte{},
		Ticks:        []map[string]string{},
		Hosted:       hosted,
		ExtenderData: map[string]map[string][]byte{},
		TaskUpdateIDs: map[string]bool{},
		HostedTasks: map[string][]adaptix.TaskData{},
		RunningTasks: map[string]map[string]adaptix.TaskData{},
		MultipartHelperTaskIDs: map[string]bool{},
		MultipartDownloadData: map[string][]byte{},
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

func (ts *FakeTeamserver) encodeTasks(agent adaptix.AgentData, tasks []adaptix.TaskData) ([]byte, error) {
	packed, err := ts.AgentExt.PackTasks(agent, tasks)
	if err != nil {
		return nil, err
	}
	return ts.AgentExt.Encrypt(packed, agent.SessionKey)
}

func (ts *FakeTeamserver) recordTaskLifecycleLocked(event string, task adaptix.TaskData) {
	ts.TaskLifecycle = append(ts.TaskLifecycle, map[string]any{
		"event": event,
		"agent_id": task.AgentId,
		"task_id": task.TaskId,
		"command_line": task.CommandLine,
		"sync": task.Sync,
		"data_size": len(task.Data),
	})
}

func (ts *FakeTeamserver) enqueueTask(agentId string, cmdline string, client string, taskData adaptix.TaskData) {
	ts.TaskMu.Lock()
	defer ts.TaskMu.Unlock()
	if taskData.AgentId == "" {
		taskData.AgentId = agentId
	}
	if taskData.TaskId == "" {
		taskData.TaskId = fmt.Sprintf("%08x", 0x44440000+ts.TasksQueued)
	}
	if taskData.CommandLine == "" {
		taskData.CommandLine = cmdline
	}
	if taskData.Client == "" {
		taskData.Client = client
	}
	if taskData.StartDate == 0 {
		taskData.StartDate = time.Now().Unix()
	}
	ts.HostedTasks[taskData.AgentId] = append(ts.HostedTasks[taskData.AgentId], taskData)
	ts.TasksQueued++
	ts.TaskQueued = true
	ts.recordTaskLifecycleLocked("created", taskData)
}

func (ts *FakeTeamserver) dequeueAvailable(agentId string, availableSize int) []adaptix.TaskData {
	ts.TaskMu.Lock()
	defer ts.TaskMu.Unlock()
	queue := ts.HostedTasks[agentId]
	used := 0
	count := 0
	for count < len(queue) {
		task := queue[count]
		// Match Teamserver.extractHostedTasks: equality does not fit.
		if availableSize <= 0 || used+len(task.Data) >= availableSize {
			break
		}
		used += len(task.Data)
		count++
		if task.Sync || task.Type == adaptix.TASK_TYPE_BROWSER {
			if ts.RunningTasks[agentId] == nil {
				ts.RunningTasks[agentId] = map[string]adaptix.TaskData{}
			}
			ts.RunningTasks[agentId][task.TaskId] = task
		}
		ts.recordTaskLifecycleLocked("sent", task)
	}
	if count == 0 {
		return nil
	}
	tasks := append([]adaptix.TaskData(nil), queue[:count]...)
	ts.HostedTasks[agentId] = append([]adaptix.TaskData(nil), queue[count:]...)
	ids := make([]string, 0, len(tasks))
	for _, task := range tasks {
		ids = append(ids, task.TaskId)
	}
	ts.TaskDispatchBatches = append(ts.TaskDispatchBatches, ids)
	return tasks
}

func (ts *FakeTeamserver) prepareMultipartFixture(agent adaptix.AgentData) error {
	ts.TaskMu.Lock()
	if len(ts.MultipartFixtureSizes) == 0 || ts.MultipartFixtureIndex >= len(ts.MultipartFixtureSizes) || ts.MultipartStage != "" {
		ts.TaskMu.Unlock()
		return nil
	}
	ts.MultipartBytes = ts.MultipartFixtureSizes[ts.MultipartFixtureIndex]
	ts.MultipartFileVerified = false
	ts.MultipartCatVerified = false
	ts.MultipartResultVerified = false
	ts.MultipartStage = "preparing_upload"
	ts.TaskMu.Unlock()

	payload := make([]byte, ts.MultipartBytes)
	alphabet := []byte("API2Channel-multipart-fixture-0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ\r\n")
	for index := range payload {
		payload[index] = alphabet[index%len(alphabet)]
	}
	sum := sha256.Sum256(payload)
	ts.MultipartPayload = string(payload)
	ts.MultipartPayloadSHA256 = fmt.Sprintf("%x", sum)
	ts.MultipartRemotePath = fmt.Sprintf("api2channel_multipart_fixture_%d.txt", ts.MultipartFixtureIndex+1)
	if ts.AgentOutputDir != "" {
		ts.MultipartFilePath = filepath.Join(ts.AgentOutputDir, ts.MultipartRemotePath)
	}
	upload, _, err := ts.AgentExt.CreateCommand(agent, map[string]any{
		"command": "upload",
		"remote_path": ts.MultipartRemotePath,
		"local_file": base64.StdEncoding.EncodeToString(payload),
		"message": "e2e multipart upload",
	})
	if err != nil {
		ts.TaskMu.Lock()
		ts.MultipartFailure = "create upload: " + err.Error()
		ts.MultipartStage = "failed"
		ts.TaskMu.Unlock()
		return err
	}
	upload.TaskId = fmt.Sprintf("%08x", 0x33334444+ts.MultipartFixtureIndex*3)
	upload.AgentId = agent.Id
	upload.CommandLine = "upload"
	ts.TaskMu.Lock()
	ts.MultipartUploadTaskID = upload.TaskId
	ts.MultipartDeferredTask = &upload
	ts.MultipartStage = "memory_queued"
	ts.TaskMu.Unlock()
	return nil
}

func (ts *FakeTeamserver) queueMultipartCat(agent adaptix.AgentData) error {
	catTask, _, err := ts.AgentExt.CreateCommand(agent, map[string]any{
		"command": "download",
		"file": ts.MultipartRemotePath,
		"message": "e2e capacity download",
	})
	if err != nil {
		return err
	}
	catTask.TaskId = fmt.Sprintf("%08x", 0x33334445+ts.MultipartFixtureIndex*3)
	catTask.AgentId = agent.Id
	catTask.CommandLine = "download"
	ts.TaskMu.Lock()
	ts.MultipartCatTaskID = catTask.TaskId
	ts.MultipartStage = "download_queued"
	ts.TaskMu.Unlock()
	ts.TsTaskCreate(agent.Id, "download "+ts.MultipartRemotePath, "", catTask)
	return nil
}

func (ts *FakeTeamserver) queueMultipartRm(agent adaptix.AgentData) error {
	rmTask, _, err := ts.AgentExt.CreateCommand(agent, map[string]any{
		"command": "rm",
		"path": ts.MultipartRemotePath,
		"message": "e2e multipart cleanup",
	})
	if err != nil {
		return err
	}
	rmTask.TaskId = fmt.Sprintf("%08x", 0x33334446+ts.MultipartFixtureIndex*3)
	rmTask.AgentId = agent.Id
	rmTask.CommandLine = "rm"
	ts.TaskMu.Lock()
	ts.MultipartRmTaskID = rmTask.TaskId
	ts.MultipartStage = "rm_queued"
	ts.TaskMu.Unlock()
	ts.TsTaskCreate(agent.Id, "rm "+ts.MultipartRemotePath, "", rmTask)
	return nil
}

func (ts *FakeTeamserver) verifyMultipartFile() error {
	if ts.MultipartFilePath == "" {
		return errors.New("multipart file path is unavailable")
	}
	content, err := os.ReadFile(ts.MultipartFilePath)
	if err != nil {
		return err
	}
	sum := sha256.Sum256(content)
	actual := fmt.Sprintf("%x", sum)
	if len(content) != ts.MultipartBytes || actual != ts.MultipartPayloadSHA256 {
		return fmt.Errorf(
			"uploaded file mismatch: got_bytes=%d want_bytes=%d got_sha256=%s want_sha256=%s",
			len(content), ts.MultipartBytes, actual, ts.MultipartPayloadSHA256,
		)
	}
	return nil
}

func (ts *FakeTeamserver) releaseDeferredMultipartTask(dispatched []adaptix.TaskData) {
	ts.TaskMu.Lock()
	if ts.MultipartStage != "memory_queued" || ts.MultipartDeferredTask == nil {
		ts.TaskMu.Unlock()
		return
	}
	helperSent := false
	for _, task := range dispatched {
		if ts.MultipartHelperTaskIDs[task.TaskId] {
			helperSent = true
			break
		}
	}
	if !helperSent {
		ts.TaskMu.Unlock()
		return
	}
	deferred := *ts.MultipartDeferredTask
	ts.MultipartDeferredTask = nil
	ts.MultipartStage = "upload_queued"
	ts.MultipartQueued = true
	ts.TaskMu.Unlock()
	// The real command path invokes TsTaskCreate only after CreateCommand
	// returns.  Deferring this until the helper has been pulled deterministically
	// exercises the production interleaving window instead of atomically packing
	// COMMAND_SAVEMEMORY and COMMAND_UPLOAD.
	ts.TsTaskCreate(deferred.AgentId, deferred.CommandLine, "", deferred)
}

func (ts *FakeTeamserver) maybeQueueRegularTask(agent adaptix.AgentData) error {
	ts.TaskMu.Lock()
	if ts.TaskCommand == "" || ts.RegularTasksQueued >= ts.TaskTarget || ts.RegularTaskPreparing {
		ts.TaskMu.Unlock()
		return nil
	}
	if len(ts.MultipartFixtureSizes) > 0 && ts.MultipartStage != "complete" {
		ts.TaskMu.Unlock()
		return nil
	}
	if ts.RegularTasksQueued > 0 {
		previousID := fmt.Sprintf("%08x", 0x11112222+ts.RegularTasksQueued-1)
		if !ts.TaskUpdateIDs[previousID] || time.Now().Before(ts.NextTaskAt) {
			ts.TaskMu.Unlock()
			return nil
		}
	}
	index := ts.RegularTasksQueued
	ts.RegularTaskPreparing = true
	ts.TaskMu.Unlock()

	task, _, err := ts.AgentExt.CreateCommand(agent, map[string]any{
		"command": ts.TaskCommand,
		"message": fmt.Sprintf("e2e codec task %d", index+1),
	})
	if err != nil {
		ts.TaskMu.Lock()
		ts.RegularTaskPreparing = false
		ts.TaskMu.Unlock()
		return err
	}
	task.TaskId = fmt.Sprintf("%08x", 0x11112222+index)
	task.AgentId = agent.Id
	task.CommandLine = ts.TaskCommand
	ts.TsTaskCreate(agent.Id, ts.TaskCommand, "", task)
	ts.TaskMu.Lock()
	ts.RegularTasksQueued++
	ts.RegularTaskPreparing = false
	ts.TaskMu.Unlock()
	return nil
}

func (ts *FakeTeamserver) TsAgentGetHostedAll(agentId string, maxDataSize int) ([]byte, error) {
	if ts.AgentExt != nil && ts.TaskCommand != "" {
		agent, ok := ts.Agents[agentId]
		if !ok {
			return nil, fmt.Errorf("agent %s not found for task generation", agentId)
		}
		if err := ts.prepareMultipartFixture(agent); err != nil {
			return nil, err
		}
		if err := ts.maybeQueueRegularTask(agent); err != nil {
			return nil, err
		}
		tasks, err := ts.TsTaskGetAvailableAll(agentId, maxDataSize)
		if err != nil {
			return nil, err
		}
		if len(tasks) == 0 {
			return []byte{}, nil
		}
		encoded, err := ts.encodeTasks(agent, tasks)
		if err != nil {
			return nil, err
		}
		ts.releaseDeferredMultipartTask(tasks)
		return encoded, nil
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
	cmd := exec.Command(program, args...)
	cmd.Dir = workingDir
	output, err := cmd.CombinedOutput()
	if err != nil {
		return fmt.Errorf("%v: %s", err, string(output))
	}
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
	ts.TaskMu.Lock()
	if ts.MultipartStage == "preparing_upload" && !taskData.Sync {
		ts.MultipartHelperTaskIDs[taskData.TaskId] = true
	}
	ts.TaskMu.Unlock()
	ts.enqueueTask(agentId, cmdline, client, taskData)
}
func (ts *FakeTeamserver) TsTaskUpdate(agentId string, data adaptix.TaskData) {
	if data.TaskId == "" {
		return
	}
	ts.TaskMu.Lock()
	running, ok := ts.RunningTasks[agentId][data.TaskId]
	if !ok {
		rejected := data
		rejected.AgentId = agentId
		ts.recordTaskLifecycleLocked("update_rejected_not_running", rejected)
		ts.TaskMu.Unlock()
		return
	}
	if data.TaskId == ts.MultipartCatTaskID && !data.Completed {
		data.AgentId = agentId
		ts.recordTaskLifecycleLocked("download_progress", running)
		ts.TaskMu.Unlock()
		return
	}
	delete(ts.RunningTasks[agentId], data.TaskId)
	data.AgentId = agentId
	ts.TaskUpdates = append(ts.TaskUpdates, data)
	ts.TaskUpdateIDs[data.TaskId] = true
	ts.recordTaskLifecycleLocked("updated", running)
	uploadDone := data.TaskId == ts.MultipartUploadTaskID && data.Completed
	catDone := data.TaskId == ts.MultipartCatTaskID && data.Completed
	rmDone := data.TaskId == ts.MultipartRmTaskID && data.Completed
	if data.TaskId == "11112222" {
		// Keep the second task unavailable long enough for the agent to enter one
		// genuine no-output Sleep cycle. This catches seconds/milliseconds bugs.
		ts.NextTaskAt = time.Now().Add(3 * time.Second)
	}
	ts.TaskMu.Unlock()

	agent, exists := ts.Agents[agentId]
	if !exists {
		return
	}
	if uploadDone {
		if err := ts.verifyMultipartFile(); err != nil {
			ts.TaskMu.Lock()
			ts.MultipartFailure = "upload verification: " + err.Error()
			ts.MultipartStage = "failed"
			ts.TaskMu.Unlock()
			return
		}
		ts.TaskMu.Lock()
		ts.MultipartFileVerified = true
		ts.MultipartStage = "upload_completed"
		ts.TaskMu.Unlock()
		if err := ts.queueMultipartCat(agent); err != nil {
			ts.TaskMu.Lock()
			ts.MultipartFailure = "create cat: " + err.Error()
			ts.MultipartStage = "failed"
			ts.TaskMu.Unlock()
		}
		return
	}
	if catDone {
		ts.TaskMu.Lock()
		if !ts.MultipartResultVerified && ts.MultipartFailure == "" {
			ts.MultipartFailure = "download completed without full length/hash verification"
		}
		ts.MultipartStage = "download_completed"
		ts.TaskMu.Unlock()
		if err := ts.queueMultipartRm(agent); err != nil {
			ts.TaskMu.Lock()
			ts.MultipartFailure = "create rm: " + err.Error()
			ts.MultipartStage = "failed"
			ts.TaskMu.Unlock()
		}
		return
	}
	if rmDone {
		ts.TaskMu.Lock()
		if !ts.MultipartResultVerified && ts.MultipartFailure == "" {
			ts.MultipartFailure = "cleanup completed without verified upload/download round trip"
			ts.MultipartStage = "failed"
		} else if ts.MultipartFailure == "" {
			ts.MultipartFixturesCompleted++
			ts.MultipartFixtureIndex++
			if ts.MultipartFixtureIndex < len(ts.MultipartFixtureSizes) {
				ts.MultipartStage = ""
				ts.MultipartDeferredTask = nil
			} else {
				ts.MultipartStage = "complete"
			}
		}
		ts.TaskMu.Unlock()
	}
}
func (ts *FakeTeamserver) TsTaskGetAvailableAll(agentId string, availableSize int) ([]adaptix.TaskData, error) {
	if _, ok := ts.Agents[agentId]; !ok {
		return nil, fmt.Errorf("agent %s not found for task retrieval", agentId)
	}
	return ts.dequeueAvailable(agentId, availableSize), nil
}
func (ts *FakeTeamserver) taskQueueSnapshot() (map[string][]string, map[string][]string) {
	ts.TaskMu.Lock()
	defer ts.TaskMu.Unlock()
	hosted := map[string][]string{}
	running := map[string][]string{}
	for agentId, tasks := range ts.HostedTasks {
		for _, task := range tasks {
			hosted[agentId] = append(hosted[agentId], task.TaskId)
		}
	}
	for agentId, tasks := range ts.RunningTasks {
		for taskId := range tasks {
			running[agentId] = append(running[agentId], taskId)
		}
		sort.Strings(running[agentId])
	}
	return hosted, running
}
func (ts *FakeTeamserver) TsDownloadAdd(agentId string, fileId string, fileName string, fileSize int64) error {
	ts.TaskMu.Lock()
	ts.MultipartDownloadData[fileId] = []byte{}
	ts.TaskMu.Unlock()
	return nil
}
func (ts *FakeTeamserver) TsDownloadUpdate(fileId string, state int, data []byte) error {
	ts.TaskMu.Lock()
	ts.MultipartDownloadData[fileId] = append(ts.MultipartDownloadData[fileId], data...)
	ts.TaskMu.Unlock()
	return nil
}
func (ts *FakeTeamserver) TsDownloadClose(fileId string, reason int) error {
	ts.TaskMu.Lock()
	content := append([]byte(nil), ts.MultipartDownloadData[fileId]...)
	delete(ts.MultipartDownloadData, fileId)
	sum := sha256.Sum256(content)
	actual := fmt.Sprintf("%x", sum)
	if len(content) == ts.MultipartBytes && actual == ts.MultipartPayloadSHA256 {
		ts.MultipartCatVerified = true
		ts.MultipartResultVerified = ts.MultipartFileVerified
		ts.MultipartFailure = ""
	} else {
		ts.MultipartFailure = fmt.Sprintf("download mismatch: got=%d/%s want=%d/%s", len(content), actual, ts.MultipartBytes, ts.MultipartPayloadSHA256)
	}
	ts.TaskMu.Unlock()
	return nil
}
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
	multipartBytes := flag.Int("multipart-bytes", 0, "deterministic upload/download fixture size; zero disables the capacity driver")
	multipartMultichunkBytes := flag.Int("multipart-multichunk-bytes", 0, "second fixture size that must cross the generated connector chunk boundary")
	buildAgent := flag.Bool("build-agent", false, "build a Windows agent after listener.Start() using this listener profile")
	agentConfigPath := flag.String("agent-config", "", "agent config JSON used with -build-agent")
	agentWatermark := flag.String("agent-watermark", "be4c0149", "beacon agent watermark")
	agentOutputDir := flag.String("agent-output-dir", "", "directory for the generated Windows agent")
	agentResultOut := flag.String("agent-result-out", "", "write agent build result JSON as soon as the payload is ready")
	agentProgressOut := flag.String("agent-progress-out", "", "write the current agent build stage for E2E diagnostics")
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
	ts.AgentOutputDir = *agentOutputDir
	if *multipartBytes != 0 && (*multipartBytes < 10240 || *multipartBytes > 1024*1024) {
		fmt.Fprintln(os.Stderr, "-multipart-bytes must be zero or between 10240 and 1048576")
		os.Exit(2)
	}
	if *multipartMultichunkBytes != 0 && (*multipartMultichunkBytes < 10240 || *multipartMultichunkBytes > 1024*1024) {
		fmt.Fprintln(os.Stderr, "-multipart-multichunk-bytes must be zero or between 10240 and 1048576")
		os.Exit(2)
	}
	if *multipartMultichunkBytes != 0 && *multipartBytes == 0 {
		fmt.Fprintln(os.Stderr, "-multipart-multichunk-bytes requires -multipart-bytes")
		os.Exit(2)
	}
	if *multipartBytes != 0 {
		ts.MultipartFixtureSizes = append(ts.MultipartFixtureSizes, *multipartBytes)
	}
	if *multipartMultichunkBytes != 0 {
		ts.MultipartFixtureSizes = append(ts.MultipartFixtureSizes, *multipartMultichunkBytes)
	}
	if *buildAgent && !*startListener {
		fmt.Fprintln(os.Stderr, "-build-agent requires -start so the payload is derived from a running listener instance")
		os.Exit(2)
	}
	if *buildAgent && (*agentPluginPath == "" || *agentModuleDir == "" || *agentConfigPath == "" || *agentOutputDir == "" || *agentResultOut == "") {
		fmt.Fprintln(os.Stderr, "-build-agent requires -agent-plugin, -agent-module-dir, -agent-config, -agent-output-dir, and -agent-result-out")
		os.Exit(2)
	}
	if *agentPluginPath != "" {
		if *agentModuleDir == "" {
			fmt.Fprintln(os.Stderr, "-agent-module-dir is required with -agent-plugin")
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
		agentPlugin := initAgentPlugin(ts, *agentModuleDir, *agentWatermark)
		ts.AgentPlugin = agentPlugin
		ts.AgentExt = agentPlugin.GetExtender()
		if *taskCodecCommand != "" {
			ts.TaskCommand = *taskCodecCommand
			ts.TaskTarget = 2
		}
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

		var profile []byte
		if *startListener {
			if err := ext.Start(); err != nil {
				fmt.Fprintln(os.Stderr, "listener start:", err)
				os.Exit(1)
			}
			result["started"] = true
			profile, err = ext.GetProfile()
			if err != nil {
				fmt.Fprintln(os.Stderr, "listener get running profile:", err)
				os.Exit(1)
			}
		} else {
			profile, err = ext.GetProfile()
			if err != nil {
				fmt.Fprintln(os.Stderr, "listener get profile:", err)
				os.Exit(1)
			}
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
			if *buildAgent {
				publishAgentBuildProgress(*agentProgressOut, "generate_profiles", nil)
				buildProfile := adaptix.BuildProfile{
					BuilderId:   "standalone",
					AgentConfig: string(mustRead(*agentConfigPath)),
					ListenerProfiles: []adaptix.TransportProfile{{
						Watermark: listenerData.Watermark,
						Profile:   profile,
					}},
				}
				agentProfiles, err := ts.AgentPlugin.GenerateProfiles(buildProfile)
				if err != nil {
					publishAgentBuildProgress(*agentProgressOut, "generate_profiles", err)
					fmt.Fprintln(os.Stderr, "GenerateProfiles:", err)
					os.Exit(1)
				}
				publishAgentBuildProgress(*agentProgressOut, "build_payload", nil)
				payload, filename, err := ts.AgentPlugin.BuildPayload(buildProfile, agentProfiles)
				if err != nil {
					publishAgentBuildProgress(*agentProgressOut, "build_payload", err)
					fmt.Fprintln(os.Stderr, "BuildPayload:", err)
					os.Exit(1)
				}
				publishAgentBuildProgress(*agentProgressOut, "write_payload", nil)
				if err := os.MkdirAll(*agentOutputDir, 0o755); err != nil {
					fmt.Fprintln(os.Stderr, "mkdir agent output:", err)
					os.Exit(1)
				}
				outputPath := filepath.Join(*agentOutputDir, filename)
				if err := os.WriteFile(outputPath, payload, 0o700); err != nil {
					fmt.Fprintln(os.Stderr, "write agent payload:", err)
					os.Exit(1)
				}
				agentBuild := map[string]any{
					"generated":           true,
					"filename":            filename,
					"output_path":         outputPath,
					"payload_size":        len(payload),
					"agent_profile_count": len(agentProfiles),
					"listener_started":    true,
					"profile_obtained_after_start": true,
					"profile_source":      "running_listener_instance",
					"listener_watermark":  listenerData.Watermark,
					"watermark_source":    "listener_create_result",
				}
				result["agent_build"] = agentBuild
				readyBytes, err := json.MarshalIndent(agentBuild, "", "  ")
				if err != nil {
					fmt.Fprintln(os.Stderr, "marshal agent result:", err)
					os.Exit(1)
				}
				if err := os.MkdirAll(filepath.Dir(*agentResultOut), 0o755); err != nil {
					fmt.Fprintln(os.Stderr, "mkdir agent result:", err)
					os.Exit(1)
				}
				resultTmp := *agentResultOut + ".tmp"
				if err := os.WriteFile(resultTmp, readyBytes, 0o600); err != nil {
					fmt.Fprintln(os.Stderr, "write agent result:", err)
					os.Exit(1)
				}
				if err := os.Rename(resultTmp, *agentResultOut); err != nil {
					fmt.Fprintln(os.Stderr, "publish agent result:", err)
					os.Exit(1)
				}
			}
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

	regularTaskUpdates := 0
	for index := 0; index < ts.TaskTarget; index++ {
		if ts.TaskUpdateIDs[fmt.Sprintf("%08x", 0x11112222+index)] {
			regularTaskUpdates++
		}
	}
	hostedTasks, runningTasks := ts.taskQueueSnapshot()
	result["fake_teamserver"] = map[string]any{
		"agents":        ts.Agents,
		"processed":     ts.Processed,
		"ticks":         ts.Ticks,
		"extender_data": ts.ExtenderData,
		"task_queued":   ts.TaskQueued,
		"tasks_queued":  ts.TasksQueued,
		"regular_tasks_queued": ts.RegularTasksQueued,
		"regular_task_updates": regularTaskUpdates,
		"task_target":   ts.TaskTarget,
		"task_updates":  ts.TaskUpdates,
		"task_update_ids": ts.TaskUpdateIDs,
		"process_errors": ts.ProcessErrors,
		"hosted_tasks": hostedTasks,
		"running_tasks": runningTasks,
		"task_lifecycle": ts.TaskLifecycle,
		"task_dispatch_batches": ts.TaskDispatchBatches,
		"multipart_bytes": ts.MultipartBytes,
		"multipart_fixture_sizes": ts.MultipartFixtureSizes,
		"multipart_fixtures_completed": ts.MultipartFixturesCompleted,
		"multipart_queued": ts.MultipartQueued,
		"multipart_stage": ts.MultipartStage,
		"multipart_helper_task_ids": ts.MultipartHelperTaskIDs,
		"multipart_upload_task_id": ts.MultipartUploadTaskID,
		"multipart_cat_task_id": ts.MultipartCatTaskID,
		"multipart_rm_task_id": ts.MultipartRmTaskID,
		"multipart_payload_sha256": ts.MultipartPayloadSHA256,
		"multipart_remote_path": ts.MultipartRemotePath,
		"multipart_file_verified": ts.MultipartFileVerified,
		"multipart_cat_verified": ts.MultipartCatVerified,
		"multipart_result_verified": ts.MultipartResultVerified,
		"multipart_failure": ts.MultipartFailure,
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
    multipart_bytes: int = 0,
    multipart_multichunk_bytes: int = 0,
    build_agent: bool = False,
    agent_config: Path | None = None,
    agent_watermark: str = "be4c0149",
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
        if agent_module_dir is None:
            raise WorkspaceError("agent_plugin requires agent_module_dir")
        cmd.extend([
            "-agent-plugin",
            str(agent_plugin),
            "-agent-module-dir",
            str(agent_module_dir),
            "-agent-watermark",
            agent_watermark,
        ])
        if task_codec_command:
            cmd.extend(["-task-codec-command", task_codec_command])
        if multipart_bytes:
            cmd.extend(["-multipart-bytes", str(multipart_bytes)])
        if multipart_multichunk_bytes:
            cmd.extend(["-multipart-multichunk-bytes", str(multipart_multichunk_bytes)])
    if build_agent:
        if not start_listener:
            raise WorkspaceError("build_agent requires start_listener")
        if agent_plugin is None or agent_module_dir is None or agent_config is None:
            raise WorkspaceError("build_agent requires agent_plugin, agent_module_dir, and agent_config")
        agent_output_dir = work_dir / "agents"
        agent_result_out = work_dir / "agent_ready.json"
        agent_progress_out = work_dir / "agent_build_progress.json"
        cmd.extend([
            "-build-agent",
            "-agent-config",
            str(agent_config),
            "-agent-output-dir",
            str(agent_output_dir),
            "-agent-result-out",
            str(agent_result_out),
            "-agent-progress-out",
            str(agent_progress_out),
        ])
    env = os.environ.copy()
    env.setdefault("GOPROXY", "https://proxy.golang.org,direct")
    env.setdefault("GOSUMDB", "sum.golang.org")
    env.setdefault("GOTOOLCHAIN", "local")
    env["GOEXPERIMENT"] = env.get("GOEXPERIMENT", "jsonv2,greenteagc")
    build_timeout = 1800 if build_agent else 120
    completed = subprocess.run(
        cmd,
        cwd=harness_dir,
        env=env,
        text=True,
        capture_output=True,
        timeout=max(120, hold_seconds + build_timeout),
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
    cache_dir: Path | None = None,
) -> Path:
    """Prepare a real beacon-agent distribution without rebuilding common objects per variant.

    A multi-variant E2E invocation supplies one shared, ephemeral cache.  The
    first worker builds the current framework plugin and the connector-specific
    x64 object set once.  Every worker clones those immutable objects, removes
    only its Connector x64 object, and recompiles that object with its unique
    loopback Mock port.  Plugin BuildPayload remains responsible for compiling
    config.o and linking the final payload from the running Listener profile.
    """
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

    dist = agent_build / "dist"
    beacon_root = agent_build / "src_beacon"

    def copy_object_dirs(source_root: Path, target_root: Path) -> None:
        for object_dir in sorted(source_root.glob("objects_*")):
            if not object_dir.is_dir():
                continue
            target = target_root / object_dir.name
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(object_dir, target, copy_function=shutil.copy2)

    def build_full_base() -> None:
        if (agent_build / "go.mod").exists():
            run_cmd(["go", "mod", "tidy"], agent_build, timeout=300)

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
        run_cmd(["make", "x64"], beacon_root, timeout=900)
        copy_object_dirs(beacon_root, dist)

    connector_objects: list[str] = []
    if cache_dir is None:
        build_full_base()
        if e2e_mock_port:
            connector_objects = recompile_variant_connectors(
                beacon_root,
                connector_files,
                e2e_mock_port,
            )
            copy_object_dirs(beacon_root, dist)
        base_reused = False
    else:
        cache_dir = cache_dir.resolve()
        cache_dist = cache_dir / "dist"
        ready = cache_dir / "ready.json"
        with agent_resource_cache_lock(cache_dir):
            if not ready.exists() or not (cache_dist / "agent_beacon.so").exists():
                if cache_dist.exists():
                    shutil.rmtree(cache_dist)
                build_full_base()
                shutil.copytree(dist, cache_dist, copy_function=shutil.copy2)
                ready.write_text(
                    json.dumps(
                        {
                            "schema_version": 1,
                            "strategy": "shared_precompiled_agent_objects",
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )

        if dist.exists():
            shutil.rmtree(dist)
        shutil.copytree(cache_dist, dist, copy_function=shutil.copy2)
        copy_object_dirs(dist, beacon_root)
        connector_objects = recompile_variant_connectors(
            beacon_root,
            connector_files,
            e2e_mock_port,
        )
        copy_object_dirs(beacon_root, dist)
        base_reused = True

    if not (dist / "agent_beacon.so").exists():
        raise WorkspaceError(f"agent builder did not produce agent_beacon.so in {dist}")
    (dist / "agent_resource_strategy.json").write_text(
        json.dumps(
            {
                "strategy": (
                    "shared_base_plus_variant_connector"
                    if base_reused
                    else "single_worker_full_base"
                ),
                "shared_base_objects_reused": base_reused,
                "variant_recompiled_objects": connector_objects,
                "mock_port": e2e_mock_port,
                "payload_build": "real_agent_plugin_config_o_plus_link",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return dist


@contextmanager
def agent_resource_cache_lock(cache_dir: Path):
    """Serialize creation of one immutable shared Agent object cache."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        yield
        return
    import fcntl

    lock_path = cache_dir / "build.lock"
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def recompile_variant_connectors(
    beacon_root: Path,
    connector_files: list[Path],
    e2e_mock_port: int,
) -> list[str]:
    """Recompile only port-sensitive generated Connector x64 objects."""
    if not e2e_mock_port:
        return []
    objects: list[str] = []
    for connector in connector_files:
        if connector.suffix != ".cpp" or not connector.stem.startswith("Connector"):
            continue
        suffix = connector.stem.removeprefix("Connector")
        object_dir = beacon_root / f"objects_{suffix.lower()}"
        object_name = f"{connector.stem}.x64.o"
        dependency_name = f"{connector.stem}.x64.d"
        if not object_dir.is_dir():
            raise WorkspaceError(
                f"shared Agent object cache lacks connector directory {object_dir.name}"
            )
        for name in (object_name, dependency_name):
            target = object_dir / name
            if target.exists():
                target.unlink()
        objects.append(f"{object_dir.name}/{object_name}")
    if not objects:
        raise WorkspaceError("no generated Connector x64 object was selected for Mock rebuild")

    compiler = os.environ.get("CXX_X64", "x86_64-w64-mingw32-g++")
    run_cmd(
        [
            "make",
            "x64",
            f"CXX_X64={compiler} -DLLMCC_E2E_MOCK_PORT={e2e_mock_port}",
        ],
        beacon_root,
        timeout=900,
    )
    missing = [name for name in objects if not (beacon_root / name).exists()]
    if missing:
        raise WorkspaceError(
            "variant Connector rebuild did not produce expected objects: "
            + ", ".join(missing)
        )
    return objects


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
    agent_watermark: str = "be4c0149",
    agent_plugin: Path | None = None,
    agent_module_dir: Path | None = None,
    task_codec_command: str = "",
    multipart_bytes: int = 0,
    multipart_multichunk_bytes: int = 0,
    e2e_mock_port: int = 0,
    agent_resource_cache: Path | None = None,
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    if e2e_mock_port < 0 or e2e_mock_port > 65535:
        raise WorkspaceError("e2e_mock_port must be 0 or a TCP port in the range 1..65535")
    if multipart_bytes != 0 and not 10240 <= multipart_bytes <= 1024 * 1024:
        raise WorkspaceError("multipart_bytes must be zero or between 10240 and 1048576")
    if multipart_multichunk_bytes != 0 and not 10240 <= multipart_multichunk_bytes <= 1024 * 1024:
        raise WorkspaceError("multipart_multichunk_bytes must be zero or between 10240 and 1048576")
    if multipart_multichunk_bytes != 0 and multipart_bytes == 0:
        raise WorkspaceError("multipart_multichunk_bytes requires multipart_bytes")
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

    if generate_agent and (skip_listener or not start_listener):
        raise WorkspaceError(
            "--generate-agent requires --start-listener; agent.exe must be built from "
            "the profile of that already-started listener instance"
        )
    if generate_agent and listener_config is None:
        raise WorkspaceError(
            "--generate-agent requires --listener-config so the running listener can produce its profile"
        )

    runtime_agent_plugin = agent_plugin
    runtime_agent_module_dir = agent_module_dir
    agent_config_copy: Path | None = None
    if generate_agent:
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
            cache_dir=agent_resource_cache,
        )
        result["agent_builder_dist"] = str(agent_dist)
        strategy_path = agent_dist / "agent_resource_strategy.json"
        if strategy_path.exists():
            result["agent_resource_strategy"] = load_json_file(strategy_path)
        runtime_agent_plugin = agent_dist / "agent_beacon.so"
        runtime_agent_module_dir = agent_dist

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
            agent_plugin=runtime_agent_plugin,
            agent_module_dir=runtime_agent_module_dir,
            task_codec_command=task_codec_command,
            multipart_bytes=multipart_bytes,
            multipart_multichunk_bytes=multipart_multichunk_bytes,
            build_agent=generate_agent,
            agent_config=agent_config_copy,
            agent_watermark=agent_watermark,
        )
        result["listener_harness"] = harness_result
        harness_returncode = harness_result.get("_harness_returncode", 0)
        if (
            isinstance(harness_returncode, int)
            and not isinstance(harness_returncode, bool)
            and harness_returncode != 0
        ):
            result["_command_returncode"] = harness_returncode
        if generate_agent:
            agent_build = harness_result.get("agent_build")
            if not isinstance(agent_build, dict):
                raise WorkspaceError(
                    "running listener did not publish an agent build result from its own profile"
                )
            result["agent_build"] = agent_build

    return result
