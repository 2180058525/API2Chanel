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

const (
	feishuBaseURL       = "https://open.feishu.cn"
	maxHTTPResponseSize = 64 << 20
	maxTextMessageBytes = 153600
)

var llmccE2EMockPort string

func endpointURL(official string) (string, error) {
	u, err := url.Parse(official)
	if err != nil || u.Scheme == "" || u.Host == "" {
		return "", fmt.Errorf("invalid official endpoint")
	}
	if llmccE2EMockPort == "" {
		return u.String(), nil
	}
	port, err := strconv.Atoi(llmccE2EMockPort)
	if err != nil || port < 1 || port > 65535 {
		return "", errors.New("LLMCC_E2E_MOCK_PORT must be in 1..65535")
	}
	mockOrigin := "http://127.0.0.1:" + strconv.Itoa(port)
	mockURL, err := url.Parse(mockOrigin)
	if err != nil {
		return "", errors.New("invalid loopback mock origin")
	}
	u.Scheme = mockURL.Scheme
	u.Host = mockURL.Host
	return u.String(), nil
}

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
	tokenIssuedAt    time.Time
	tokenExpiry      time.Time
	refreshing       bool
	refreshDone      chan struct{}
}

type apiBase struct {
	Code int    `json:"code"`
	Msg  string `json:"msg"`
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
	ChatID     string      `json:"chat_id"`
	MsgType    string      `json:"msg_type"`
	CreateTime string      `json:"create_time"`
	Deleted    bool        `json:"deleted"`
	Sender     struct {
		ID        string `json:"id"`
		TenantKey string `json:"tenant_key"`
	} `json:"sender"`
	Body MessageBody `json:"body"`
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

type MessageObservation int

const (
	MessagePresent MessageObservation = iota
	MessageDeleted
	MessageAbsent
)

func NewAPIClient(appID, appSecret string) *APIClient {
	return &APIClient{
		appID: appID, appSecret: appSecret,
		httpClient: &http.Client{Timeout: 30 * time.Second},
	}
}

func (c *APIClient) tokenNeedsRefresh(now time.Time) bool {
	if c.token == "" || !c.tokenExpiry.After(now.Add(60*time.Second)) {
		return true
	}
	lifetime := c.tokenExpiry.Sub(c.tokenIssuedAt)
	trigger := c.tokenIssuedAt.Add(lifetime * 8 / 10)
	early := c.tokenExpiry.Add(-300 * time.Second)
	if early.Before(trigger) {
		trigger = early
	}
	return !now.Before(trigger)
}

func (c *APIClient) ExchangeToken(ctx context.Context, force bool) error {
	c.mu.Lock()
	if !force && !c.tokenNeedsRefresh(time.Now()) {
		c.mu.Unlock()
		return nil
	}
	if c.refreshing {
		done := c.refreshDone
		c.mu.Unlock()
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-done:
			c.mu.Lock()
			ok := c.token != "" && c.tokenExpiry.After(time.Now().Add(60*time.Second))
			c.mu.Unlock()
			if !ok {
				return errors.New("token refresh failed")
			}
			return nil
		}
	}
	c.refreshing = true
	c.refreshDone = make(chan struct{})
	c.mu.Unlock()

	var finalErr error
	backoff := []time.Duration{time.Second, 2 * time.Second, 4 * time.Second, 8 * time.Second, 16 * time.Second}
	for attempt := 0; attempt < len(backoff); attempt++ {
		body, _ := json.Marshal(map[string]string{"app_id": c.appID, "app_secret": c.appSecret})
		official := feishuBaseURL + "/open-apis/auth/v3/tenant_access_token/internal"
		endpoint, err := endpointURL(official)
		if err != nil {
			finalErr = err
			break
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(body))
		if err != nil {
			finalErr = err
			break
		}
		req.Header.Set("Content-Type", "application/json; charset=utf-8")
		resp, err := c.httpClient.Do(req)
		if err == nil {
			raw, readErr := readBounded(resp.Body, 2<<20)
			resp.Body.Close()
			if readErr != nil {
				finalErr = readErr
			} else {
				var tr struct {
					apiBase
					Token  string `json:"tenant_access_token"`
					Expire int    `json:"expire"`
				}
				if err := json.Unmarshal(raw, &tr); err == nil && resp.StatusCode == 200 && tr.Code == 0 && tr.Token != "" && tr.Expire > 0 {
					now := time.Now()
					c.mu.Lock()
					c.token, c.tokenIssuedAt = tr.Token, now
					c.tokenExpiry = now.Add(time.Duration(tr.Expire) * time.Second)
					c.mu.Unlock()
					finalErr = nil
					logInfo("tenant token refreshed expire=%ds", tr.Expire)
					break
				} else if resp.StatusCode < 500 && resp.StatusCode != 429 {
					finalErr = &APIError{HTTPStatus: resp.StatusCode, Code: tr.Code, Message: tr.Msg}
					break
				} else {
					finalErr = &APIError{HTTPStatus: resp.StatusCode, Code: tr.Code, Message: tr.Msg}
				}
			}
		} else {
			finalErr = err
		}
		if attempt+1 < len(backoff) {
			select {
			case <-ctx.Done():
				finalErr = ctx.Err()
				attempt = len(backoff)
			case <-time.After(backoff[attempt]):
			}
		}
	}
	c.mu.Lock()
	c.refreshing = false
	close(c.refreshDone)
	c.mu.Unlock()
	return finalErr
}

func readBounded(r io.Reader, limit int64) ([]byte, error) {
	lr := &io.LimitedReader{R: r, N: limit + 1}
	b, err := io.ReadAll(lr)
	if err != nil {
		return nil, err
	}
	if int64(len(b)) > limit {
		return nil, errors.New("HTTP response exceeds bounded limit")
	}
	return b, nil
}

func (c *APIClient) do(ctx context.Context, method, path string, body any, out any, allowTerminal bool) error {
	for replay := 0; replay < 2; replay++ {
		if err := c.ExchangeToken(ctx, replay == 1); err != nil {
			return err
		}
		var payload []byte
		var err error
		if body != nil {
			payload, err = json.Marshal(body)
			if err != nil {
				return err
			}
		}
		endpoint, err := endpointURL(feishuBaseURL + path)
		if err != nil {
			return err
		}
		req, err := http.NewRequestWithContext(ctx, method, endpoint, bytes.NewReader(payload))
		if err != nil {
			return err
		}
		c.mu.Lock()
		token := c.token
		c.mu.Unlock()
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("Content-Type", "application/json; charset=utf-8")
		resp, err := c.httpClient.Do(req)
		if err != nil {
			return err
		}
		raw, err := readBounded(resp.Body, maxHTTPResponseSize)
		resp.Body.Close()
		if err != nil {
			return err
		}
		var base apiBase
		if len(raw) > 0 {
			_ = json.Unmarshal(raw, &base)
		}
		if resp.StatusCode == 401 && replay == 0 {
			c.mu.Lock()
			c.token = ""
			c.mu.Unlock()
			continue
		}
		if allowTerminal && (resp.StatusCode == 404 || base.Code == 230110 || base.Code == 230050 || base.Code == 232009) {
			return nil
		}
		if resp.StatusCode < 200 || resp.StatusCode >= 300 || (len(raw) > 0 && base.Code != 0) {
			retryAfter := time.Duration(0)
			if sec, _ := strconv.Atoi(resp.Header.Get("Retry-After")); sec > 0 {
				retryAfter = time.Duration(sec) * time.Second
			}
			return &APIError{HTTPStatus: resp.StatusCode, Code: base.Code, Message: base.Msg, RetryAfter: retryAfter}
		}
		if out != nil && len(raw) > 0 {
			if err := json.Unmarshal(raw, out); err != nil {
				return err
			}
		}
		return nil
	}
	return errors.New("401 refresh replay exhausted")
}

func addQuery(path string, q url.Values) string {
	if len(q) == 0 {
		return path
	}
	return path + "?" + q.Encode()
}

func (c *APIClient) ListChatsPage(ctx context.Context, pageToken string) (ChatPage, error) {
	q := url.Values{"page_size": {"20"}, "types": {"group"}}
	if pageToken != "" {
		q.Set("page_token", pageToken)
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

func (c *APIClient) GetChat(ctx context.Context, id string) (Chat, error) {
	var r struct {
		apiBase
		Data Chat `json:"data"`
	}
	err := c.do(ctx, http.MethodGet, "/open-apis/im/v1/chats/"+url.PathEscape(id)+"?user_id_type=open_id", nil, &r, false)
	r.Data.ChatID = id
	return r.Data, err
}

func (c *APIClient) DeleteChat(ctx context.Context, id string) error {
	return c.do(ctx, http.MethodDelete, "/open-apis/im/v1/chats/"+url.PathEscape(id), nil, nil, true)
}

func (c *APIClient) ListMessagesPage(ctx context.Context, chatID, pageToken, startTime string) (MessagePage, error) {
	q := url.Values{
		"container_id_type": {"chat"}, "container_id": {chatID},
		"sort_type": {"ByCreateTimeAsc"}, "page_size": {"50"},
	}
	if pageToken != "" {
		q.Set("page_token", pageToken)
	}
	if startTime != "" {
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

func (c *APIClient) GetMessage(ctx context.Context, id string) (Message, MessageObservation, error) {
	var r struct {
		apiBase
		Data struct {
			Items []Message `json:"items"`
		} `json:"data"`
	}
	err := c.do(ctx, http.MethodGet, "/open-apis/im/v1/messages/"+url.PathEscape(id)+"?user_id_type=open_id", nil, &r, false)
	if err != nil {
		if IsMessageTerminal(err) {
			return Message{}, MessageAbsent, nil
		}
		return Message{}, MessageAbsent, err
	}
	if len(r.Data.Items) == 0 {
		return Message{}, MessageAbsent, nil
	}
	if len(r.Data.Items) != 1 || r.Data.Items[0].MessageID != id {
		return Message{}, MessageAbsent, errors.New("get_message cardinality or identity mismatch")
	}
	if r.Data.Items[0].Deleted {
		return r.Data.Items[0], MessageDeleted, nil
	}
	return r.Data.Items[0], MessagePresent, nil
}

func encodeTextContent(env Envelope) (string, string, error) {
	envelopeText, err := json.Marshal(env)
	if err != nil {
		return "", "", err
	}
	outer, err := json.Marshal(struct {
		Text string `json:"text"`
	}{Text: string(envelopeText)})
	return string(outer), string(envelopeText), err
}

func (c *APIClient) SendMessage(ctx context.Context, chatID, uuid string, env Envelope) (Message, error) {
	if len(uuid) == 0 || len(uuid) > 50 {
		return Message{}, errors.New("message uuid must be 1..50 characters")
	}
	content, envelopeText, err := encodeTextContent(env)
	if err != nil {
		return Message{}, err
	}
	body := struct {
		ReceiveID string `json:"receive_id"`
		MsgType   string `json:"msg_type"`
		Content   string `json:"content"`
		UUID      string `json:"uuid"`
	}{chatID, "text", content, uuid}
	raw, err := json.Marshal(body)
	if err != nil {
		return Message{}, err
	}
	if len(raw) > maxTextMessageBytes {
		return Message{}, errors.New("serialized Feishu text request exceeds 153600 bytes")
	}
	var r struct {
		apiBase
		Data Message `json:"data"`
	}
	if err := c.do(ctx, http.MethodPost, "/open-apis/im/v1/messages?receive_id_type=chat_id", body, &r, false); err != nil {
		return Message{}, err
	}
	if r.Data.MessageID == "" || r.Data.ChatID != chatID || r.Data.MsgType != "text" {
		return Message{}, errors.New("send_message response identity mismatch")
	}
	var echoed Envelope
	echoedText, err := decodeEnvelopeContent(r.Data.Body.Content, &echoed)
	if err != nil || echoedText != envelopeText {
		return Message{}, errors.New("send_message response text wrapper mismatch")
	}
	return r.Data, nil
}

func (c *APIClient) DeleteMessage(ctx context.Context, id string) error {
	return c.do(ctx, http.MethodDelete, "/open-apis/im/v1/messages/"+url.PathEscape(id), nil, nil, true)
}

func validateNoDuplicateKeys(raw []byte) error {
	dec := json.NewDecoder(bytes.NewReader(raw))
	var walk func() error
	walk = func() error {
		tok, err := dec.Token()
		if err != nil {
			return err
		}
		switch d := tok.(type) {
		case json.Delim:
			switch d {
			case '{':
				seen := map[string]bool{}
				for dec.More() {
					keyTok, err := dec.Token()
					if err != nil {
						return err
					}
					key, ok := keyTok.(string)
					if !ok || seen[key] {
						return errors.New("duplicate or invalid JSON object key")
					}
					seen[key] = true
					if err := walk(); err != nil {
						return err
					}
				}
				_, err = dec.Token()
				return err
			case '[':
				for dec.More() {
					if err := walk(); err != nil {
						return err
					}
				}
				_, err = dec.Token()
				return err
			}
		}
		return nil
	}
	if err := walk(); err != nil {
		return err
	}
	if dec.More() {
		return errors.New("trailing JSON data")
	}
	return nil
}

func decodeEnvelopeContent(content string, out *Envelope) (string, error) {
	raw := []byte(content)
	if err := validateNoDuplicateKeys(raw); err != nil {
		return "", err
	}
	var outer map[string]json.RawMessage
	if err := json.Unmarshal(raw, &outer); err != nil || len(outer) != 1 {
		return "", errors.New("body.content must be exactly {text:string}")
	}
	textRaw, ok := outer["text"]
	if !ok {
		return "", errors.New("body.content missing text")
	}
	var text string
	if err := json.Unmarshal(textRaw, &text); err != nil || strings.TrimSpace(text) == "" {
		return "", errors.New("body.content text must be a non-empty string")
	}
	if err := validateNoDuplicateKeys([]byte(text)); err != nil {
		return "", err
	}
	dec := json.NewDecoder(strings.NewReader(text))
	dec.DisallowUnknownFields()
	if err := dec.Decode(out); err != nil {
		return "", err
	}
	return text, nil
}

func IsCursorError(err error) bool {
	var e *APIError
	return errors.As(err, &e) && e.Code == 230001
}

func IsMessageTerminal(err error) bool {
	var e *APIError
	return errors.As(err, &e) && (e.HTTPStatus == 404 || e.Code == 230050 || e.Code == 230110 || e.Code == 232009)
}

func IsForbidden(err error) bool {
	var e *APIError
	return errors.As(err, &e) && (e.HTTPStatus == 403 || e.Code == 230002 || e.Code == 232011)
}
