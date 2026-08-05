package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync"
	"time"
)

// ==================== Feishu Calendar API Client ====================

// FSCalClient wraps Feishu Open API HTTP client for Calendar operations.
type FSCalClient struct {
	appId       string
	appSecret   string
	accessToken string
	tokenExpiry time.Time
	mu          sync.Mutex
	httpClient  *http.Client
}

// NewFSCalClient creates a new FSCalClient.
func NewFSCalClient(appId, appSecret string) *FSCalClient {
	return &FSCalClient{
		appId:      appId,
		appSecret:  appSecret,
		httpClient: &http.Client{Timeout: 30 * time.Second},
	}
}

// ==================== Auth ====================

// RequestAccessToken obtains a tenant_access_token.
// Operation: auth_get_tenant_access_token
func (c *FSCalClient) RequestAccessToken() (string, error) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if c.accessToken != "" && time.Now().Before(c.tokenExpiry) {
		return c.accessToken, nil
	}

	fcDebug("Requesting tenant_access_token (app_id=%s...)", c.appId[:minInt(8, len(c.appId))])

	body := map[string]string{
		"app_id":     c.appId,
		"app_secret": c.appSecret,
	}
	bodyBytes, _ := json.Marshal(body)

	req, err := http.NewRequest("POST",
		"https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
		bytes.NewReader(bodyBytes))
	if err != nil {
		return "", fmt.Errorf("failed to create token request: %w", err)
	}
	req.Header.Set("Content-Type", "application/json; charset=utf-8")

	resp, err := c.httpClient.Do(req)
	if err != nil {
		return "", fmt.Errorf("token request failed: %w", err)
	}
	defer resp.Body.Close()

	respBody, _ := io.ReadAll(resp.Body)

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return "", fmt.Errorf("token request HTTP %d: %s", resp.StatusCode, string(respBody[:minInt(500, len(respBody))]))
	}

	var result struct {
		Code              int    `json:"code"`
		Msg               string `json:"msg"`
		TenantAccessToken string `json:"tenant_access_token"`
		Expire            int    `json:"expire"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return "", fmt.Errorf("failed to parse token response: %w", err)
	}
	if result.Code != 0 {
		return "", fmt.Errorf("token API error code=%d msg=%s", result.Code, result.Msg)
	}

	c.accessToken = result.TenantAccessToken
	c.tokenExpiry = time.Now().Add(time.Duration(result.Expire-300) * time.Second)
	fcInfo("Tenant access token obtained (expires in %ds)", result.Expire)
	return c.accessToken, nil
}

func (c *FSCalClient) ensureToken() error {
	c.mu.Lock()
	needsRefresh := c.accessToken == "" || time.Now().After(c.tokenExpiry)
	c.mu.Unlock()

	if needsRefresh {
		_, err := c.RequestAccessToken()
		return err
	}
	return nil
}

func (c *FSCalClient) getHeaders() map[string]string {
	c.mu.Lock()
	token := c.accessToken
	c.mu.Unlock()
	return map[string]string{
		"Authorization": "Bearer " + token,
		"Content-Type":  "application/json; charset=utf-8",
	}
}

func (c *FSCalClient) doRequest(method, url string, body []byte) ([]byte, int, error) {
	if err := c.ensureToken(); err != nil {
		return nil, 0, err
	}

	for attempt := 0; attempt < 2; attempt++ {
		var reqBody io.Reader
		if body != nil {
			reqBody = bytes.NewReader(body)
		}

		req, err := http.NewRequest(method, url, reqBody)
		if err != nil {
			return nil, 0, fmt.Errorf("failed to create request: %w", err)
		}
		for k, v := range c.getHeaders() {
			req.Header.Set(k, v)
		}

		resp, err := c.httpClient.Do(req)
		if err != nil {
			return nil, 0, fmt.Errorf("request failed: %w", err)
		}
		defer resp.Body.Close()

		respBody, _ := io.ReadAll(resp.Body)
		statusCode := resp.StatusCode

		if statusCode == 400 || statusCode == 401 {
			var errResp struct {
				Code int    `json:"code"`
				Msg  string `json:"msg"`
			}
			if json.Unmarshal(respBody, &errResp) == nil {
				if errResp.Code == 99991668 || errResp.Code == 99991663 {
					fcDebug("Token expired, refreshing...")
					c.RequestAccessToken()
					continue
				}
			}
		}

		if statusCode < 200 || statusCode >= 300 {
			return respBody, statusCode, fmt.Errorf("HTTP %d: %s", statusCode, string(respBody[:minInt(500, len(respBody))]))
		}
		return respBody, statusCode, nil
	}
	return nil, 0, fmt.Errorf("request failed after token refresh")
}

// ==================== Calendar Operations ====================

type FSCalendarData struct {
	CalendarID  string `json:"calendar_id"`
	Summary     string `json:"summary"`
	Description string `json:"description"`
	Role        string `json:"role"`
	Type        string `json:"type"`
	IsDeleted   bool   `json:"is_deleted"`
}

// SearchCalendars searches calendars by query keyword.
// Operation: calendar_search
func (c *FSCalClient) SearchCalendars(query string) ([]*FSCalendarData, error) {
	fcDebug("SearchCalendars: query=%s", query)

	var allCals []*FSCalendarData
	pageToken := ""

	for {
		url := fmt.Sprintf("https://open.feishu.cn/open-apis/calendar/v4/calendars/search?page_size=20")
		if pageToken != "" {
			url += "&page_token=" + pageToken
		}

		bodyMap := map[string]string{"query": query}
		bodyBytes, _ := json.Marshal(bodyMap)

		respBody, _, err := c.doRequest("POST", url, bodyBytes)
		if err != nil {
			return nil, err
		}

		var result struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
			Data struct {
				Items     []*FSCalendarData `json:"items"`
				PageToken string            `json:"page_token"`
			} `json:"data"`
		}
		if err := json.Unmarshal(respBody, &result); err != nil {
			return nil, fmt.Errorf("failed to parse calendar search response: %w", err)
		}
		if result.Code != 0 {
			return nil, fmt.Errorf("calendar search API error code=%d msg=%s", result.Code, result.Msg)
		}

		allCals = append(allCals, result.Data.Items...)

		if result.Data.PageToken == "" {
			break
		}
		pageToken = result.Data.PageToken
	}

	fcDebug("SearchCalendars: total %d calendars", len(allCals))
	return allCals, nil
}

// CreateCalendar creates a new shared calendar.
// Operation: calendar_create
func (c *FSCalClient) CreateCalendar(summary, description, permissions string) (*FSCalendarData, error) {
	fcDebug("CreateCalendar: summary=%s, permissions=%s", summary, permissions)

	bodyMap := map[string]string{
		"summary":     summary,
		"description": description,
		"permissions": permissions,
	}
	bodyBytes, _ := json.Marshal(bodyMap)

	respBody, _, err := c.doRequest("POST", "https://open.feishu.cn/open-apis/calendar/v4/calendars", bodyBytes)
	if err != nil {
		return nil, err
	}

	var result struct {
		Code int    `json:"code"`
		Msg  string `json:"msg"`
		Data struct {
			Calendar *FSCalendarData `json:"calendar"`
		} `json:"data"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return nil, fmt.Errorf("failed to parse calendar create response: %w", err)
	}
	if result.Code != 0 {
		return nil, fmt.Errorf("calendar create API error code=%d msg=%s", result.Code, result.Msg)
	}

	fcInfo("CreateCalendar: created calendar_id=%s", result.Data.Calendar.CalendarID)
	return result.Data.Calendar, nil
}

// VerifyCalendar checks access to a calendar by listing one event.
// Operation: calendar_get / event_list (validation)
func (c *FSCalClient) VerifyCalendar(calendarID string) error {
	fcDebug("VerifyCalendar: calendar=%s", calendarID)

	// Feishu requires page_size to be at least 50 for this endpoint.
	url := fmt.Sprintf("https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events?page_size=50", calendarID)
	respBody, _, err := c.doRequest("GET", url, nil)
	if err != nil {
		return fmt.Errorf("verify calendar access failed: %w", err)
	}

	var result struct {
		Code int    `json:"code"`
		Msg  string `json:"msg"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return fmt.Errorf("failed to parse verify response: %w", err)
	}
	if result.Code != 0 {
		return fmt.Errorf("verify calendar API error code=%d msg=%s", result.Code, result.Msg)
	}

	fcInfo("VerifyCalendar: calendar %s accessible", calendarID)
	return nil
}

// ==================== Event Operations ====================

// FSEventData represents a Feishu calendar event.
type FSEventData struct {
	EventID     string `json:"event_id"`
	Summary     string `json:"summary"`
	Description string `json:"description"`
	LocationName string `json:"location_name"`
	Status      string `json:"status"`
	StartTime   string `json:"start_time"`
	EndTime     string `json:"end_time"`
	CreateTime  string `json:"create_time"`
}

// CreateEvent creates a new calendar event.
// Operation: event_create
func (c *FSCalClient) CreateEvent(calendarID, summary, description, locationName, locationAddress string, needNotification bool) (*FSEventData, error) {
	needNotify := false
	startTimestamp := fmt.Sprintf("%d", time.Now().Unix())
	endTimestamp := fmt.Sprintf("%d", time.Now().Unix()+3600)

	bodyMap := map[string]interface{}{
		"summary":          summary,
		"description":      description,
		"need_notification": needNotify,
		"start_time": map[string]string{
			"timestamp": startTimestamp,
		},
		"end_time": map[string]string{
			"timestamp": endTimestamp,
		},
	}
	if locationName != "" {
		locMap := map[string]string{"name": locationName}
		if locationAddress != "" {
			locMap["address"] = locationAddress
		}
		bodyMap["location"] = locMap
	}

	bodyBytes, _ := json.Marshal(bodyMap)

	url := fmt.Sprintf("https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events", calendarID)
	respBody, _, err := c.doRequest("POST", url, bodyBytes)
	if err != nil {
		return nil, err
	}

	var result struct {
		Code int    `json:"code"`
		Msg  string `json:"msg"`
		Data struct {
			Event struct {
				EventID   string `json:"event_id"`
				Summary   string `json:"summary"`
				Description string `json:"description"`
				Status    string `json:"status"`
				StartTime struct {
					Timestamp string `json:"timestamp"`
				} `json:"start_time"`
				EndTime struct {
					Timestamp string `json:"timestamp"`
				} `json:"end_time"`
				CreateTime string `json:"create_time"`
				Location   struct {
					Name    string `json:"name"`
					Address string `json:"address"`
				} `json:"location"`
			} `json:"event"`
		} `json:"data"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return nil, fmt.Errorf("failed to parse create event response: %w", err)
	}
	if result.Code != 0 {
		return nil, fmt.Errorf("create event API error code=%d msg=%s", result.Code, result.Msg)
	}

	return &FSEventData{
		EventID:      result.Data.Event.EventID,
		Summary:      result.Data.Event.Summary,
		Description:  result.Data.Event.Description,
		LocationName: result.Data.Event.Location.Name,
		Status:       result.Data.Event.Status,
		StartTime:    result.Data.Event.StartTime.Timestamp,
		EndTime:      result.Data.Event.EndTime.Timestamp,
		CreateTime:   result.Data.Event.CreateTime,
	}, nil
}

// GetEvent retrieves a single event by ID.
// Operation: event_get
func (c *FSCalClient) GetEvent(calendarID, eventID string) (*FSEventData, error) {
	fcDebug("GetEvent: calendar=%s, event=%s", calendarID, eventID)

	url := fmt.Sprintf("https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events/%s", calendarID, eventID)
	respBody, _, err := c.doRequest("GET", url, nil)
	if err != nil {
		return nil, err
	}

	var result struct {
		Code int    `json:"code"`
		Msg  string `json:"msg"`
		Data struct {
			Event struct {
				EventID     string `json:"event_id"`
				Summary     string `json:"summary"`
				Description string `json:"description"`
				Status      string `json:"status"`
				CreateTime  string `json:"create_time"`
				Location    struct {
					Name    string `json:"name"`
					Address string `json:"address"`
				} `json:"location"`
			} `json:"event"`
		} `json:"data"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return nil, fmt.Errorf("failed to parse get event response: %w", err)
	}
	if result.Code != 0 {
		if result.Code == 193003 || result.Code == 193001 {
			return &FSEventData{EventID: eventID, Status: "cancelled"}, nil
		}
		return nil, fmt.Errorf("get event API error code=%d msg=%s", result.Code, result.Msg)
	}

	return &FSEventData{
		EventID:      result.Data.Event.EventID,
		Summary:      result.Data.Event.Summary,
		Description:  result.Data.Event.Description,
		LocationName: result.Data.Event.Location.Name,
		Status:       result.Data.Event.Status,
		CreateTime:   result.Data.Event.CreateTime,
	}, nil
}

// ListEvents lists events with pagination using anchor_time.
// Operation: event_list
func (c *FSCalClient) ListEvents(calendarID, anchorTime, pageToken, startTime, endTime string) ([]*FSEventData, string, bool, error) {
	fcDebug("ListEvents: calendar=%s, anchor=%s, pageToken=%q", calendarID, anchorTime, pageToken)

	url := fmt.Sprintf("https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events?page_size=500", calendarID)
	if anchorTime != "" {
		url += "&anchor_time=" + anchorTime
	}
	if pageToken != "" {
		url += "&page_token=" + pageToken
	}
	if startTime != "" {
		url += "&start_time=" + startTime
	}
	if endTime != "" {
		url += "&end_time=" + endTime
	}

	respBody, _, err := c.doRequest("GET", url, nil)
	if err != nil {
		return nil, "", false, err
	}

	var result struct {
		Code int    `json:"code"`
		Msg  string `json:"msg"`
		Data struct {
			HasMore   bool   `json:"has_more"`
			PageToken string `json:"page_token"`
			SyncToken string `json:"sync_token"`
			Items     []struct {
				EventID     string `json:"event_id"`
				Summary     string `json:"summary"`
				Description string `json:"description"`
				Status      string `json:"status"`
				CreateTime  string `json:"create_time"`
				StartTime   struct {
					Timestamp string `json:"timestamp"`
				} `json:"start_time"`
				EndTime struct {
					Timestamp string `json:"timestamp"`
				} `json:"end_time"`
				Location struct {
					Name    string `json:"name"`
					Address string `json:"address"`
				} `json:"location"`
			} `json:"items"`
		} `json:"data"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return nil, "", false, fmt.Errorf("failed to parse list events response: %w", err)
	}
	if result.Code != 0 {
		return nil, "", false, fmt.Errorf("list events API error code=%d msg=%s", result.Code, result.Msg)
	}

	var events []*FSEventData
	for _, item := range result.Data.Items {
		events = append(events, &FSEventData{
			EventID:      item.EventID,
			Summary:      item.Summary,
			Description:  item.Description,
			LocationName: item.Location.Name,
			Status:       item.Status,
			StartTime:    item.StartTime.Timestamp,
			EndTime:      item.EndTime.Timestamp,
			CreateTime:   item.CreateTime,
		})
	}

	fcDebug("ListEvents: returned %d items, has_more=%v", len(events), result.Data.HasMore)
	return events, result.Data.PageToken, result.Data.HasMore, nil
}

// ListAllEvents fetches all events in a calendar (with pagination).
func (c *FSCalClient) ListAllEvents(calendarID, pageToken string) ([]*FSEventData, error) {
	var allEvents []*FSEventData
	token := pageToken

	for {
		events, nextToken, hasMore, err := c.ListEvents(calendarID, "", token, "", "")
		if err != nil {
			return nil, err
		}
		allEvents = append(allEvents, events...)
		if !hasMore || nextToken == "" {
			break
		}
		token = nextToken
	}

	return allEvents, nil
}

// PatchEvent partially updates an event's description and/or location.
// Operation: event_patch
func (c *FSCalClient) PatchEvent(calendarID, eventID, description, locationName string, needNotification bool) error {
	fcDebug("PatchEvent: calendar=%s, event=%s, desc.len=%d, location=%s", calendarID, eventID, len(description), locationName)

	bodyMap := map[string]interface{}{}
	if description != "" {
		bodyMap["description"] = description
	}
	if locationName != "" {
		bodyMap["location"] = map[string]string{"name": locationName}
	}
	bodyMap["need_notification"] = needNotification

	bodyBytes, _ := json.Marshal(bodyMap)

	url := fmt.Sprintf("https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events/%s", calendarID, eventID)
	respBody, _, err := c.doRequest("PATCH", url, bodyBytes)
	if err != nil {
		return err
	}

	var result struct {
		Code int    `json:"code"`
		Msg  string `json:"msg"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return fmt.Errorf("failed to parse patch event response: %w", err)
	}
	if result.Code != 0 {
		return fmt.Errorf("patch event API error code=%d msg=%s", result.Code, result.Msg)
	}

	return nil
}

// DeleteEvent deletes a calendar event.
// Operation: event_delete
// Treats 404/193001 and 403/193003 as success (event already gone).
func (c *FSCalClient) DeleteEvent(calendarID, eventID string) error {
	fcDebug("DeleteEvent: calendar=%s, event=%s", calendarID, eventID)

	url := fmt.Sprintf("https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events/%s", calendarID, eventID)
	respBody, statusCode, err := c.doRequest("DELETE", url, nil)
	if err != nil {
		// Check if the error is because the event is already deleted
		if statusCode == 403 || statusCode == 404 {
			var errResp struct {
				Code int    `json:"code"`
				Msg  string `json:"msg"`
			}
			if json.Unmarshal(respBody, &errResp) == nil {
				if errResp.Code == 193003 || errResp.Code == 193001 {
					fcDebug("DeleteEvent: event already deleted (code=%d), treating as success", errResp.Code)
					return nil
				}
			}
		}
		return err
	}

	var result struct {
		Code int    `json:"code"`
		Msg  string `json:"msg"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return fmt.Errorf("failed to parse delete response: %w", err)
	}
	if result.Code != 0 {
		if result.Code == 193003 || result.Code == 193001 {
			return nil
		}
		return fmt.Errorf("delete event API error code=%d msg=%s", result.Code, result.Msg)
	}

	return nil
}

// SearchEvents searches events by query keyword within a calendar.
// Operation: event_search
func (c *FSCalClient) SearchEvents(calendarID, query string) ([]*FSEventData, error) {
	fcDebug("SearchEvents: calendar=%s, query=%s", calendarID, query)

	var allEvents []*FSEventData
	pageToken := ""

	for {
		url := fmt.Sprintf("https://open.feishu.cn/open-apis/calendar/v4/calendars/%s/events/search?page_size=50", calendarID)
		if pageToken != "" {
			url += "&page_token=" + pageToken
		}

		bodyMap := map[string]string{"query": query}
		bodyBytes, _ := json.Marshal(bodyMap)

		respBody, _, err := c.doRequest("POST", url, bodyBytes)
		if err != nil {
			return nil, err
		}

		var result struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
			Data struct {
				Items     []struct {
					EventID     string `json:"event_id"`
					Summary     string `json:"summary"`
					Description string `json:"description"`
					Status      string `json:"status"`
					Location    struct {
						Name string `json:"name"`
					} `json:"location"`
				} `json:"items"`
				PageToken string `json:"page_token"`
			} `json:"data"`
		}
		if err := json.Unmarshal(respBody, &result); err != nil {
			return nil, fmt.Errorf("failed to parse search events response: %w", err)
		}
		if result.Code != 0 {
			return nil, fmt.Errorf("search events API error code=%d msg=%s", result.Code, result.Msg)
		}

		for _, item := range result.Data.Items {
			allEvents = append(allEvents, &FSEventData{
				EventID:      item.EventID,
				Summary:      item.Summary,
				Description:  item.Description,
				LocationName: item.Location.Name,
				Status:       item.Status,
			})
		}

		if result.Data.PageToken == "" {
			break
		}
		pageToken = result.Data.PageToken
	}

	return allEvents, nil
}

// ==================== Logging Helpers ====================

func fcDebug(format string, args ...interface{}) {
	logDebug("[FSCalClient] " + format, args...)
}

func fcInfo(format string, args ...interface{}) {
	logInfo("[FSCalClient] " + format, args...)
}

func fcError(format string, args ...interface{}) {
	logError("[FSCalClient] " + format, args...)
}

// ==================== Utility ====================

// Remove potential trailing newline from JSON encoder output
func trimNewline(s string) string {
	return strings.TrimRight(s, "\n\r")
}
