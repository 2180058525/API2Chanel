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
	notionBaseURL       = "https://api.notion.com"
	notionVersion       = "2026-03-11"
	maxHTTPResponseSize = 2 * 1024 * 1024
	maxRichTextSegment  = 2000
	maxRichTextItems    = 100
)

type APIClient struct {
	token       string
	http        *http.Client
	mu          sync.Mutex
	nextRequest time.Time
}

type notionUser struct {
	Object, ID, Type string
	Bot              *struct {
		Owner struct {
			Type string
			User *struct{ Object, ID, Type string } `json:"user"`
		} `json:"owner"`
	} `json:"bot"`
}
type notionPage struct {
	Object     string                     `json:"object"`
	ID         string                     `json:"id"`
	Parent     map[string]any             `json:"parent"`
	Properties map[string]json.RawMessage `json:"properties"`
	CreatedBy  struct {
		ID string `json:"id"`
	} `json:"created_by"`
	InTrash bool `json:"in_trash"`
}
type notionBlock struct {
	Object      string         `json:"object"`
	ID          string         `json:"id"`
	Parent      map[string]any `json:"parent"`
	Type        string         `json:"type"`
	HasChildren bool           `json:"has_children"`
	InTrash     bool           `json:"in_trash"`
	CreatedTime string         `json:"created_time"`
	Paragraph   *richBody      `json:"paragraph,omitempty"`
	Code        *richBody      `json:"code,omitempty"`
	ChildPage   *struct {
		Title string `json:"title"`
	} `json:"child_page,omitempty"`
}
type richBody struct {
	RichText []richText `json:"rich_text"`
	Language string     `json:"language,omitempty"`
}
type richText struct {
	PlainText string `json:"plain_text,omitempty"`
	Type      string `json:"type,omitempty"`
	Text      *struct {
		Content string `json:"content"`
	} `json:"text,omitempty"`
}
type pageList struct {
	Object, Type  string
	Results       []notionPage                             `json:"results"`
	NextCursor    *string                                  `json:"next_cursor"`
	HasMore       bool                                     `json:"has_more"`
	RequestStatus *struct{ Type, IncompleteReason string } `json:"request_status"`
}
type blockList struct {
	Object, Type string
	Results      []notionBlock `json:"results"`
	NextCursor   *string       `json:"next_cursor"`
	HasMore      bool          `json:"has_more"`
}

type apiError struct {
	Status        int
	Code, Message string
}

func (e *apiError) Error() string {
	return fmt.Sprintf("notion API status=%d code=%s message=%s", e.Status, e.Code, redact(e.Message))
}

func newAPIClient(token string, timeout time.Duration) *APIClient {
	return &APIClient{token: token, http: &http.Client{Timeout: timeout}}
}

func (c *APIClient) throttle(ctx context.Context) error {
	c.mu.Lock()
	wait := time.Until(c.nextRequest)
	if wait < 0 {
		wait = 0
	}
	c.nextRequest = time.Now().Add(wait + 500*time.Millisecond) // contract budget: 2 req/s globally per client
	c.mu.Unlock()
	if wait == 0 {
		return nil
	}
	t := time.NewTimer(wait)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-t.C:
		return nil
	}
}

func (c *APIClient) do(ctx context.Context, method, path string, body any, out any) error {
	var payload []byte
	var err error
	if body != nil {
		payload, err = json.Marshal(body)
		if err != nil {
			return err
		}
		if len(payload) > 500000 {
			return fmt.Errorf("notion request exceeds documented 500KB limit: %d", len(payload))
		}
	}
	for attempt := 0; attempt < 6; attempt++ {
		if err := c.throttle(ctx); err != nil {
			return err
		}
		var reader io.Reader
		if payload != nil {
			reader = bytes.NewReader(payload)
		}
		req, err := http.NewRequestWithContext(ctx, method, notionBaseURL+path, reader)
		if err != nil {
			return err
		}
		req.Header.Set("Authorization", "Bearer "+c.token)
		req.Header.Set("Notion-Version", notionVersion)
		if body != nil {
			req.Header.Set("Content-Type", "application/json")
		}
		resp, err := c.http.Do(req)
		if err != nil {
			if attempt == 5 {
				return err
			}
			if err := sleepContext(ctx, backoff(attempt)); err != nil {
				return err
			}
			continue
		}
		limited := io.LimitReader(resp.Body, maxHTTPResponseSize+1)
		data, readErr := io.ReadAll(limited)
		resp.Body.Close()
		if readErr != nil {
			return readErr
		}
		if len(data) > maxHTTPResponseSize {
			return fmt.Errorf("notion response exceeds %d bytes", maxHTTPResponseSize)
		}
		logDebug("api method=%s path=%s status=%d bytes=%d", method, path, resp.StatusCode, len(data))
		if resp.StatusCode >= 200 && resp.StatusCode < 300 {
			if out != nil && len(data) != 0 {
				if err := json.Unmarshal(data, out); err != nil {
					return fmt.Errorf("decode notion response: %w", err)
				}
			}
			return nil
		}
		var ne struct{ Code, Message string }
		_ = json.Unmarshal(data, &ne)
		if resp.StatusCode == 429 || resp.StatusCode == 529 {
			if attempt == 5 {
				return &apiError{resp.StatusCode, ne.Code, ne.Message}
			}
			d := retryAfter(resp.Header.Get("Retry-After"), attempt)
			if err := sleepContext(ctx, d); err != nil {
				return err
			}
			continue
		}
		if resp.StatusCode == 409 || resp.StatusCode == 500 || resp.StatusCode == 503 || resp.StatusCode == 504 {
			if attempt == 5 {
				return &apiError{resp.StatusCode, ne.Code, ne.Message}
			}
			if err := sleepContext(ctx, backoff(attempt)); err != nil {
				return err
			}
			continue
		}
		return &apiError{resp.StatusCode, ne.Code, ne.Message}
	}
	return errors.New("notion retry budget exhausted")
}

func backoff(attempt int) time.Duration {
	d := time.Second << attempt
	if d > 60*time.Second {
		return 60 * time.Second
	}
	return d
}
func retryAfter(value string, attempt int) time.Duration {
	n, err := strconv.Atoi(strings.TrimSpace(value))
	if err == nil && n >= 0 {
		return time.Duration(n)*time.Second + 200*time.Millisecond
	}
	return backoff(attempt)
}
func sleepContext(ctx context.Context, d time.Duration) error {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-t.C:
		return nil
	}
}

func (c *APIClient) ResolvePATIdentity(ctx context.Context) (string, string, error) {
	var u notionUser
	if err := c.do(ctx, http.MethodGet, "/v1/users/me", nil, &u); err != nil {
		return "", "", err
	}
	if !validUUID(u.ID) {
		return "", "", errors.New("credential_shape_mismatch: missing principal UUID")
	}
	if u.Type == "person" {
		return u.ID, u.ID, nil
	}
	if u.Type != "bot" || u.Bot == nil || u.Bot.Owner.Type != "user" || u.Bot.Owner.User == nil || !validUUID(u.Bot.Owner.User.ID) || u.Bot.Owner.User.Type != "person" {
		return "", "", errors.New("credential_shape_mismatch: PAT must be user-owned")
	}
	return u.ID, u.Bot.Owner.User.ID, nil
}

// SearchRootPage is one cursor page. page_size is intentionally omitted by contract.
func (c *APIClient) SearchRootPage(ctx context.Context, listenerName, cursor string) (pageList, error) {
	body := map[string]any{"query": listenerName, "filter": map[string]any{"property": "object", "value": "page", "in_trash": false}}
	if cursor != "" {
		body["start_cursor"] = cursor
	}
	var out pageList
	err := c.do(ctx, http.MethodPost, "/v1/search", body, &out)
	return out, err
}

func (c *APIClient) RetrievePage(ctx context.Context, id string) (notionPage, error) {
	var out notionPage
	err := c.do(ctx, http.MethodGet, "/v1/pages/"+url.PathEscape(id), nil, &out)
	return out, err
}

func (c *APIClient) CreateRootPage(ctx context.Context, listenerName, marker string) (notionPage, error) {
	body := pageCreateBody(map[string]any{"type": "workspace", "workspace": true}, listenerName, marker)
	var out notionPage
	err := c.do(ctx, http.MethodPost, "/v1/pages", body, &out)
	return out, err
}

func (c *APIClient) CreateChildPage(ctx context.Context, parentID, title, marker string) (notionPage, error) {
	body := pageCreateBody(map[string]any{"type": "page_id", "page_id": parentID}, title, marker)
	var out notionPage
	err := c.do(ctx, http.MethodPost, "/v1/pages", body, &out)
	return out, err
}

func pageCreateBody(parent map[string]any, title, marker string) map[string]any {
	return map[string]any{"parent": parent, "properties": map[string]any{"title": map[string]any{"type": "title", "title": []any{map[string]any{"type": "text", "text": map[string]any{"content": title}}}}}, "children": []any{map[string]any{"type": "paragraph", "paragraph": map[string]any{"rich_text": []any{map[string]any{"type": "text", "text": map[string]any{"content": marker}}}}}}}
}

// ListBlockChildren is one cursor page. page_size is intentionally omitted by contract.
func (c *APIClient) ListBlockChildren(ctx context.Context, parentID, cursor string) (blockList, error) {
	path := "/v1/blocks/" + url.PathEscape(parentID) + "/children"
	if cursor != "" {
		path += "?start_cursor=" + url.QueryEscape(cursor)
	}
	var out blockList
	err := c.do(ctx, http.MethodGet, path, nil, &out)
	return out, err
}

func (c *APIClient) RetrieveBlock(ctx context.Context, id string) (notionBlock, error) {
	var out notionBlock
	err := c.do(ctx, http.MethodGet, "/v1/blocks/"+url.PathEscape(id), nil, &out)
	return out, err
}

func (c *APIClient) AppendEnvelope(ctx context.Context, parentID, envelope string) (string, error) {
	if len(envelope) > maxRichTextSegment*maxRichTextItems {
		return "", errors.New("envelope exceeds rich_text capacity")
	}
	items := make([]any, 0, (len(envelope)+maxRichTextSegment-1)/maxRichTextSegment)
	for i := 0; i < len(envelope); i += maxRichTextSegment {
		end := i + maxRichTextSegment
		if end > len(envelope) {
			end = len(envelope)
		}
		items = append(items, map[string]any{"type": "text", "text": map[string]any{"content": envelope[i:end]}})
	}
	if len(items) == 0 {
		items = append(items, map[string]any{"type": "text", "text": map[string]any{"content": ""}})
	}
	body := map[string]any{"children": []any{map[string]any{"type": "code", "code": map[string]any{"language": "json", "rich_text": items}}}, "position": map[string]any{"type": "end", "end": map[string]any{}}}
	var out blockList
	if err := c.do(ctx, http.MethodPatch, "/v1/blocks/"+url.PathEscape(parentID)+"/children", body, &out); err != nil {
		return "", err
	}
	if len(out.Results) != 1 || !validUUID(out.Results[0].ID) {
		return "", errors.New("append response did not contain exactly one block")
	}
	return out.Results[0].ID, nil
}

func (c *APIClient) DeleteBlock(ctx context.Context, id string) error {
	var out notionBlock
	if err := c.do(ctx, http.MethodDelete, "/v1/blocks/"+url.PathEscape(id), nil, &out); err != nil {
		return err
	}
	if out.ID != id || !out.InTrash {
		return errors.New("delete_block did not return requested trashed block")
	}
	return nil
}

func (c *APIClient) TrashPage(ctx context.Context, id string) error {
	var out notionPage
	if err := c.do(ctx, http.MethodPatch, "/v1/pages/"+url.PathEscape(id), map[string]any{"in_trash": true}, &out); err != nil {
		return err
	}
	if out.ID != id || !out.InTrash {
		return errors.New("trash_page did not return requested trashed page")
	}
	return nil
}

func pageTitle(p notionPage) string {
	for _, raw := range p.Properties {
		var prop struct {
			Type  string     `json:"type"`
			Title []richText `json:"title"`
		}
		if json.Unmarshal(raw, &prop) == nil && prop.Type == "title" {
			return joinRichText(prop.Title)
		}
	}
	return ""
}
func joinRichText(v []richText) string {
	var b strings.Builder
	for _, x := range v {
		if x.PlainText != "" {
			b.WriteString(x.PlainText)
		} else if x.Text != nil {
			b.WriteString(x.Text.Content)
		}
	}
	return b.String()
}
func blockText(b notionBlock) string {
	if b.Type == "paragraph" && b.Paragraph != nil {
		return joinRichText(b.Paragraph.RichText)
	}
	if b.Type == "code" && b.Code != nil {
		return joinRichText(b.Code.RichText)
	}
	return ""
}
func isAPIStatus(err error, status int) bool {
	var ae *apiError
	return errors.As(err, &ae) && ae.Status == status
}
