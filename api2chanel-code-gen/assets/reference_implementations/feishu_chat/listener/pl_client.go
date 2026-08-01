package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
)

const feishuBaseURL = "https://open.feishu.cn"

type APIError struct {
	HTTPStatus int
	Code       int
	Message    string
	RetryAfter time.Duration
}

func (e *APIError) Error() string {
	return fmt.Sprintf("feishu http=%d code=%d: %s", e.HTTPStatus, e.Code, e.Message)
}

type APIClient struct {
	appID, appSecret string
	httpClient       *http.Client
	mu               sync.Mutex
	token            string
	tokenExpiry      time.Time
	baseURL          string
}

type apiBase struct {
	Code int    `json:"code"`
	Msg  string `json:"msg"`
}
type tokenResponse struct {
	Code   int    `json:"code"`
	Msg    string `json:"msg"`
	Token  string `json:"tenant_access_token"`
	Expire int    `json:"expire"`
}

type Chat struct {
	ChatID           string `json:"chat_id"`
	Name             string `json:"name"`
	Description      string `json:"description"`
	TenantKey        string `json:"tenant_key"`
	ChatMode         string `json:"chat_mode"`
	ChatType         string `json:"chat_type"`
	GroupMessageType string `json:"group_message_type"`
	ChatStatus       string `json:"chat_status"`
}

type MessageBody struct {
	Content string `json:"content"`
}
type Message struct {
	MessageID  string      `json:"message_id"`
	RootID     string      `json:"root_id"`
	ParentID   string      `json:"parent_id"`
	ThreadID   string      `json:"thread_id"`
	ChatID     string      `json:"chat_id"`
	MsgType    string      `json:"msg_type"`
	CreateTime string      `json:"create_time"`
	Deleted    bool        `json:"deleted"`
	Body       MessageBody `json:"body"`
}

type ChatPage struct {
	Items     []Chat
	NextToken string
	HasMore   bool
}
type MessagePage struct {
	Items     []Message
	NextToken string
	HasMore   bool
}

func NewAPIClient(appID, appSecret string) *APIClient {
	return &APIClient{appID: appID, appSecret: appSecret, baseURL: feishuBaseURL, httpClient: &http.Client{Timeout: 15 * time.Second}}
}

func (c *APIClient) ExchangeToken(ctx context.Context, force bool) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if !force && c.token != "" && time.Until(c.tokenExpiry) >= 30*time.Minute {
		return nil
	}
	body, _ := json.Marshal(map[string]string{"app_id": c.appID, "app_secret": c.appSecret})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.baseURL+"/open-apis/auth/v3/tenant_access_token/internal", bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json; charset=utf-8")
	resp, err := c.httpClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	b, err := io.ReadAll(io.LimitReader(resp.Body, 2<<20))
	if err != nil {
		return err
	}
	var tr tokenResponse
	if err := json.Unmarshal(b, &tr); err != nil {
		return fmt.Errorf("token response: %w", err)
	}
	if resp.StatusCode != 200 || tr.Code != 0 || tr.Token == "" || tr.Expire <= 0 {
		return &APIError{HTTPStatus: resp.StatusCode, Code: tr.Code, Message: tr.Msg}
	}
	c.token, c.tokenExpiry = tr.Token, time.Now().Add(time.Duration(tr.Expire)*time.Second)
	logInfo("tenant authentication succeeded expire=%ds", tr.Expire)
	return nil
}

func (c *APIClient) do(ctx context.Context, method, path string, body any, out any, knownDelete bool) error {
	for attempt := 0; attempt < 2; attempt++ {
		if err := c.ExchangeToken(ctx, attempt > 0); err != nil {
			return err
		}
		var rd io.Reader
		if body != nil {
			b, err := json.Marshal(body)
			if err != nil {
				return err
			}
			rd = bytes.NewReader(b)
		}
		req, err := http.NewRequestWithContext(ctx, method, c.baseURL+path, rd)
		if err != nil {
			return err
		}
		c.mu.Lock()
		token := c.token
		c.mu.Unlock()
		req.Header.Set("Authorization", "Bearer "+token)
		if body != nil {
			req.Header.Set("Content-Type", "application/json; charset=utf-8")
		}
		resp, err := c.httpClient.Do(req)
		if err != nil {
			return err
		}
		b, readErr := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
		resp.Body.Close()
		if readErr != nil {
			return readErr
		}
		var base apiBase
		_ = json.Unmarshal(b, &base)
		if resp.StatusCode == 401 && attempt == 0 {
			c.mu.Lock()
			c.token = ""
			c.mu.Unlock()
			continue
		}
		if knownDelete && (base.Code == 230110 || base.Code == 232006 || base.Code == 232009) {
			return nil
		}
		if resp.StatusCode < 200 || resp.StatusCode >= 300 || base.Code != 0 {
			retry := time.Duration(0)
			if s := resp.Header.Get("Retry-After"); s != "" {
				if n, _ := strconv.Atoi(s); n > 0 {
					retry = time.Duration(n) * time.Second
				}
			}
			return &APIError{HTTPStatus: resp.StatusCode, Code: base.Code, Message: base.Msg, RetryAfter: retry}
		}
		if out != nil && len(b) > 0 {
			if err := json.Unmarshal(b, out); err != nil {
				return err
			}
		}
		return nil
	}
	return errors.New("authentication refresh retry exhausted")
}

func addQuery(path string, q url.Values) string {
	if len(q) == 0 {
		return path
	}
	return path + "?" + q.Encode()
}

// ListChatsPage intentionally omits page_size because the official minimum is unknown and the contract says request_mode=omit.
func (c *APIClient) ListChatsPage(ctx context.Context, token string) (ChatPage, error) {
	q := url.Values{}
	q.Set("sort_type", "ByCreateTimeAsc")
	if token != "" {
		q.Set("page_token", token)
	}
	var r struct {
		apiBase
		Data struct {
			Items     []Chat `json:"items"`
			PageToken string `json:"page_token"`
			HasMore   bool   `json:"has_more"`
		} `json:"data"`
	}
	err := c.do(ctx, http.MethodGet, addQuery("/open-apis/im/v1/chats", q), nil, &r, false)
	return ChatPage{Items: r.Data.Items, NextToken: r.Data.PageToken, HasMore: r.Data.HasMore}, err
}

func (c *APIClient) CreateChat(ctx context.Context, marker, uuid string) (Chat, error) {
	if len(uuid) > 50 {
		return Chat{}, errors.New("chat uuid exceeds 50 chars")
	}
	q := url.Values{}
	q.Set("uuid", uuid)
	q.Set("user_id_type", "open_id")
	body := map[string]any{"name": marker, "description": marker, "chat_mode": "group", "chat_type": "private", "group_message_type": "chat", "join_message_visibility": "not_anyone", "leave_message_visibility": "not_anyone", "membership_approval": "no_approval_required"}
	var r struct {
		apiBase
		Data Chat `json:"data"`
	}
	err := c.do(ctx, http.MethodPost, addQuery("/open-apis/im/v1/chats", q), body, &r, false)
	return r.Data, err
}

func (c *APIClient) GetChat(ctx context.Context, id string) (Chat, error) {
	var r struct {
		apiBase
		Data Chat `json:"data"`
	}
	err := c.do(ctx, http.MethodGet, "/open-apis/im/v1/chats/"+url.PathEscape(id)+"?user_id_type=open_id", nil, &r, false)
	r.Data.ChatID = id
	return r.Data, err
}

func (c *APIClient) DeleteChat(ctx context.Context, id string, known bool) error {
	return c.do(ctx, http.MethodDelete, "/open-apis/im/v1/chats/"+url.PathEscape(id), nil, nil, known)
}

func (c *APIClient) ListMessagesPage(ctx context.Context, containerType, containerID, sortType, token, startTime string) (MessagePage, error) {
	if containerType != "chat" && containerType != "thread" {
		return MessagePage{}, errors.New("invalid container type")
	}
	q := url.Values{}
	q.Set("container_id_type", containerType)
	q.Set("container_id", containerID)
	q.Set("sort_type", sortType)
	q.Set("page_size", "20")
	if token != "" {
		q.Set("page_token", token)
	}
	if containerType == "chat" && startTime != "" {
		q.Set("start_time", startTime)
	}
	var r struct {
		apiBase
		Data struct {
			Items     []Message `json:"items"`
			PageToken string    `json:"page_token"`
			HasMore   bool      `json:"has_more"`
		} `json:"data"`
	}
	err := c.do(ctx, http.MethodGet, addQuery("/open-apis/im/v1/messages", q), nil, &r, false)
	return MessagePage{Items: r.Data.Items, NextToken: r.Data.PageToken, HasMore: r.Data.HasMore}, err
}

func (c *APIClient) GetMessage(ctx context.Context, id string) (Message, error) {
	var r struct {
		apiBase
		Data struct {
			Items []Message `json:"items"`
		} `json:"data"`
	}
	err := c.do(ctx, http.MethodGet, "/open-apis/im/v1/messages/"+url.PathEscape(id)+"?user_id_type=open_id", nil, &r, false)
	if err != nil {
		return Message{}, err
	}
	if len(r.Data.Items) != 1 {
		return Message{}, fmt.Errorf("get message cardinality=%d", len(r.Data.Items))
	}
	if r.Data.Items[0].MsgType != "text" {
		return Message{}, errors.New("non-text message")
	}
	return r.Data.Items[0], nil
}

func nestedText(envelope any) (string, error) {
	b, err := json.Marshal(envelope)
	if err != nil {
		return "", err
	}
	outer, err := json.Marshal(map[string]string{"text": string(b)})
	return string(outer), err
}

func (c *APIClient) CreateTopLevelMessage(ctx context.Context, chatID, uuid string, envelope any) (Message, error) {
	if len(uuid) > 50 {
		return Message{}, errors.New("message uuid exceeds 50 chars")
	}
	content, err := nestedText(envelope)
	if err != nil {
		return Message{}, err
	}
	body := map[string]any{"receive_id": chatID, "msg_type": "text", "content": content, "uuid": uuid}
	raw, _ := json.Marshal(body)
	if len(raw) > 150*1024 {
		return Message{}, errors.New("text request exceeds 150KB")
	}
	q := url.Values{}
	q.Set("receive_id_type", "chat_id")
	var r struct {
		apiBase
		Data Message `json:"data"`
	}
	err = c.do(ctx, http.MethodPost, addQuery("/open-apis/im/v1/messages", q), body, &r, false)
	return r.Data, err
}

func (c *APIClient) ReplyToHello(ctx context.Context, helloID, uuid string, envelope any) (Message, error) {
	if len(uuid) > 50 {
		return Message{}, errors.New("message uuid exceeds 50 chars")
	}
	content, err := nestedText(envelope)
	if err != nil {
		return Message{}, err
	}
	body := map[string]any{"msg_type": "text", "content": content, "reply_in_thread": true, "uuid": uuid}
	raw, _ := json.Marshal(body)
	if len(raw) > 150*1024 {
		return Message{}, errors.New("text request exceeds 150KB")
	}
	var r struct {
		apiBase
		Data Message `json:"data"`
	}
	err = c.do(ctx, http.MethodPost, "/open-apis/im/v1/messages/"+url.PathEscape(helloID)+"/reply", body, &r, false)
	return r.Data, err
}

func (c *APIClient) DeleteMessage(ctx context.Context, id string, knownDelivered bool) error {
	return c.do(ctx, http.MethodDelete, "/open-apis/im/v1/messages/"+url.PathEscape(id), nil, nil, knownDelivered)
}

func IsCursorError(err error) bool {
	var e *APIError
	return errors.As(err, &e) && (e.Code == 230001 || e.Code == 230073 || e.Code == 232001)
}
func IsNotFound(err error) bool {
	var e *APIError
	return errors.As(err, &e) && (e.HTTPStatus == 404 || e.Code == 230110 || e.Code == 232006 || e.Code == 232009)
}
func IsForbidden(err error) bool {
	var e *APIError
	return errors.As(err, &e) && (e.HTTPStatus == 403 || e.Code == 230027 || e.Code == 232025 || e.Code == 232034)
}

func decodeEnvelopeContent(content string, out any) error {
	var outer struct {
		Text string `json:"text"`
	}
	if err := json.Unmarshal([]byte(content), &outer); err != nil {
		return err
	}
	if strings.TrimSpace(outer.Text) == "" {
		return errors.New("empty text envelope")
	}
	return json.Unmarshal([]byte(outer.Text), out)
}
