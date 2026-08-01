package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"time"

	"golang.org/x/oauth2"
	"golang.org/x/oauth2/google"
	"google.golang.org/api/drive/v3"
	"google.golang.org/api/googleapi"
	"google.golang.org/api/option"
)

// gdrvLog helper functions
func gdrvDebug(format string, args ...interface{}) {
	logDebug("[GDrive] "+format, args...)
}

func gdrvInfo(format string, args ...interface{}) {
	logInfo("[GDrive] "+format, args...)
}

func gdrvError(format string, args ...interface{}) {
	logError("[GDrive] "+format, args...)
}

func gdrvWarn(format string, args ...interface{}) {
	logWarn("[GDrive] "+format, args...)
}

// GDriveClient wraps Google Drive API client
type GDriveClient struct {
	service      *drive.Service
	refreshToken string
	clientID     string
	clientSecret string
	ctx          context.Context
}

// NewGDriveClient creates a new Google Drive API client
func NewGDriveClient(ctx context.Context, refreshToken, clientID, clientSecret string) (*GDriveClient, error) {
	gdrvDebug("Creating new GDrive client...")
	gdrvDebug("  ClientID: %s... (len=%d)", clientID[:min(10, len(clientID))], len(clientID))
	gdrvDebug("  RefreshToken: len=%d", len(refreshToken))
	gdrvDebug("  ClientSecret: len=%d", len(clientSecret))

	if refreshToken == "" || clientID == "" || clientSecret == "" {
		gdrvError("Missing OAuth2 credentials (refreshToken=%v, clientID=%v, clientSecret=%v)",
			refreshToken != "", clientID != "", clientSecret != "")
		return nil, fmt.Errorf("missing OAuth2 credentials")
	}

	gdrvDebug("Configuring OAuth2 with Google endpoint...")
	config := &oauth2.Config{
		ClientID:     clientID,
		ClientSecret: clientSecret,
		Endpoint:     google.Endpoint,
		Scopes:       []string{drive.DriveFileScope},
	}

	token := &oauth2.Token{
		RefreshToken: refreshToken,
		TokenType:    "Bearer",
		Expiry:       time.Now().Add(-time.Hour), // Force refresh
	}

	gdrvDebug("Creating OAuth2 HTTP client (forcing token refresh)...")
	client := config.Client(ctx, token)

	gdrvDebug("Creating Google Drive service...")
	service, err := drive.NewService(ctx, option.WithHTTPClient(client))
	if err != nil {
		gdrvError("Failed to create drive service: %v", err)
		return nil, fmt.Errorf("failed to create drive service: %w", err)
	}

	gdrvInfo("GDrive client created successfully")
	return &GDriveClient{
		service:      service,
		refreshToken: refreshToken,
		clientID:     clientID,
		clientSecret: clientSecret,
		ctx:          ctx,
	}, nil
}

// ListMessages lists files in the shared folder filtered by adaptix_proto=gdrive
func (c *GDriveClient) ListMessages(folderID, pageToken string) ([]*drive.File, string, error) {
	gdrvDebug("ListMessages: folder=%s, pageToken=%q", folderID, pageToken)

	q := fmt.Sprintf("'%s' in parents and trashed = false and appProperties has { key='adaptix_proto' and value='gdrive' }", folderID)

	call := c.service.Files.List().
		Q(q).
		Spaces("drive").
		PageSize(100).
		OrderBy("createdTime").
		Fields("nextPageToken,files(id,name,mimeType,createdTime,modifiedTime,size,appProperties)")

	if pageToken != "" {
		call = call.PageToken(pageToken)
	}

	files, err := call.Do()
	if err != nil {
		gdrvError("ListMessages: failed to list files (folder=%s): %v", folderID, err)
		return nil, "", fmt.Errorf("failed to list files: %w", err)
	}

	gdrvDebug("ListMessages: returned %d items, nextPageToken=%q", len(files.Files), files.NextPageToken)
	return files.Files, files.NextPageToken, nil
}

// CreateFolder creates a new folder in Drive and returns its ID
func (c *GDriveClient) CreateFolder(folderName string) (string, error) {
	gdrvInfo("CreateFolder: creating folder '%s'...", folderName)

	file := &drive.File{
		Name:     folderName,
		MimeType: "application/vnd.google-apps.folder",
	}

	created, err := c.service.Files.Create(file).Fields("id").Do()
	if err != nil {
		gdrvError("CreateFolder: failed to create folder '%s': %v", folderName, err)
		return "", fmt.Errorf("failed to create folder: %w", err)
	}

	gdrvInfo("CreateFolder: folder '%s' created, id=%s", folderName, created.Id)
	return created.Id, nil
}

// CreateChildFolder creates a folder below a known parent.
func (c *GDriveClient) CreateChildFolder(parentID, folderName string) (string, error) {
	gdrvInfo("CreateChildFolder: parent=%s name=%s", parentID, folderName)

	file := &drive.File{
		Name:     folderName,
		MimeType: "application/vnd.google-apps.folder",
		Parents:  []string{parentID},
	}
	created, err := c.service.Files.Create(file).Fields("id,name,mimeType").Do()
	if err != nil {
		return "", fmt.Errorf("failed to create child folder %q: %w", folderName, err)
	}
	return created.Id, nil
}

// ListFolders lists direct child folders. The caller follows nextPageToken.
func (c *GDriveClient) ListFolders(parentID, pageToken string) ([]*drive.File, string, error) {
	q := fmt.Sprintf(
		"'%s' in parents and trashed = false and mimeType = 'application/vnd.google-apps.folder'",
		parentID,
	)
	call := c.service.Files.List().
		Q(q).
		Spaces("drive").
		PageSize(100).
		OrderBy("createdTime").
		Fields("nextPageToken,files(id,name,mimeType,createdTime,modifiedTime)")
	if pageToken != "" {
		call = call.PageToken(pageToken)
	}
	files, err := call.Do()
	if err != nil {
		return nil, "", fmt.Errorf("failed to list child folders of %s: %w", parentID, err)
	}
	return files.Files, files.NextPageToken, nil
}

// FindFolder returns the first direct child folder with the requested name.
func (c *GDriveClient) FindFolder(parentID, folderName string) (string, error) {
	pageToken := ""
	for {
		folders, nextToken, err := c.ListFolders(parentID, pageToken)
		if err != nil {
			return "", err
		}
		for _, folder := range folders {
			if folder.Name == folderName {
				return folder.Id, nil
			}
		}
		if nextToken == "" {
			return "", nil
		}
		pageToken = nextToken
	}
}

// EnsureFolder returns an existing direct child folder or creates it.
func (c *GDriveClient) EnsureFolder(parentID, folderName string) (string, error) {
	folderID, err := c.FindFolder(parentID, folderName)
	if err != nil {
		return "", err
	}
	if folderID != "" {
		return folderID, nil
	}
	return c.CreateChildFolder(parentID, folderName)
}

const gdriveUploadChunkSize = googleapi.DefaultUploadChunkSize

// CreateMessage creates a file in the shared folder with payload and appProperties
func (c *GDriveClient) CreateMessage(folderID string, payload []byte, appProps map[string]string) (*drive.File, error) {
	return c.CreateNamedMessage(
		folderID,
		fmt.Sprintf("msg_%d.bin", time.Now().UnixNano()),
		payload,
		appProps,
	)
}

// CreateNamedMessage creates a protocol file with a stable semantic name.
func (c *GDriveClient) CreateNamedMessage(folderID, fileName string, payload []byte, appProps map[string]string) (*drive.File, error) {
	gdrvDebug("CreateNamedMessage: folder=%s, name=%s, payload=%d bytes, props=%v",
		folderID, fileName, len(payload), appProps)

	appProps["adaptix_proto"] = "gdrive"

	file := &drive.File{
		Name:          fileName,
		Parents:       []string{folderID},
		AppProperties: appProps,
		MimeType:      "application/octet-stream",
	}

	// Use resumable upload so larger payloads can be retried by the Google API client.
	call := c.service.Files.Create(file)
	call.Media(bytes.NewReader(payload),
		googleapi.ContentType("application/octet-stream"),
		googleapi.ChunkSize(gdriveUploadChunkSize),
	)

	created, err := call.Fields("id,name,createdTime,modifiedTime,appProperties,size").Do()
	if err != nil {
		gdrvError("CreateMessage: failed to create file in folder %s: %v", folderID, err)
		return nil, fmt.Errorf("failed to create file: %w", err)
	}

	gdrvDebug("CreateMessage: created file id=%s, name=%s, size=%d", created.Id, created.Name, created.Size)
	return created, nil
}

// ReadMessage downloads the media content of a file
func (c *GDriveClient) ReadMessage(fileID string) ([]byte, error) {
	gdrvDebug("ReadMessage: fileID=%s", fileID)

	resp, err := c.service.Files.Get(fileID).Download()
	if err != nil {
		gdrvError("ReadMessage: failed to download file %s: %v", fileID, err)
		return nil, fmt.Errorf("failed to download file: %w", err)
	}
	defer resp.Body.Close()

	// Read all content into buffer
	var data []byte
	buf := make([]byte, 1024)
	for {
		n, err := resp.Body.Read(buf)
		if n > 0 {
			data = append(data, buf[:n]...)
		}
		if err != nil {
			break
		}
	}

	gdrvDebug("ReadMessage: downloaded %d bytes from file %s", len(data), fileID)
	return data, nil
}

// AcknowledgeMessage permanently deletes the file
func (c *GDriveClient) AcknowledgeMessage(fileID string) error {
	gdrvDebug("AcknowledgeMessage: deleting file %s", fileID)

	err := c.service.Files.Delete(fileID).Do()
	if err != nil {
		gdrvError("AcknowledgeMessage: failed to delete file %s: %v", fileID, err)
		return fmt.Errorf("failed to delete file: %w", err)
	}

	gdrvDebug("AcknowledgeMessage: file %s deleted", fileID)
	return nil
}

// VerifyAccess verifies that the client can access the folder, with fallback
func (c *GDriveClient) VerifyAccess(folderID string) error {
	gdrvDebug("VerifyAccess: checking access to folder '%s'...", folderID)

	// Try Files.Get first (requires drive scope or drive.file scope with file access)
	_, err := c.service.Files.Get(folderID).Fields("id,name,mimeType").Do()
	if err == nil {
		gdrvInfo("VerifyAccess: folder '%s' accessible", folderID)
		return nil
	}

	gdrvWarn("VerifyAccess: Files.Get failed (scope may be insufficient): %v, trying Files.List fallback...", err)

	// Fallback: List files in folder (works with drive.file scope when folder was created by this app)
	q := fmt.Sprintf("'%s' in parents", folderID)
	_, err = c.service.Files.List().Q(q).PageSize(1).Fields("files(id)").Do()
	if err != nil {
		gdrvError("VerifyAccess: Files.List fallback also failed: %v", err)
		return fmt.Errorf("failed to access folder: %w", err)
	}

	gdrvInfo("VerifyAccess: folder '%s' accessible (verified via Files.List)", folderID)
	return nil
}

// DriveFileData represents simplified file data for internal use
type DriveFileData struct {
	ID          string
	Name        string
	MimeType    string
	Size        int64
	CreatedTime time.Time
	Properties  map[string]string
}

// ToDriveFileData converts drive.File to simplified DriveFileData
func ToDriveFileData(file *drive.File) *DriveFileData {
	if file == nil {
		return nil
	}
	created, _ := time.Parse(time.RFC3339, file.CreatedTime)
	return &DriveFileData{
		ID:          file.Id,
		Name:        file.Name,
		MimeType:    file.MimeType,
		Size:        file.Size,
		CreatedTime: created,
		Properties:  file.AppProperties,
	}
}

// MarshalJSON for debug logging
func (f *DriveFileData) MarshalJSON() ([]byte, error) {
	return json.Marshal(struct {
		ID          string            `json:"id"`
		Name        string            `json:"name"`
		MimeType    string            `json:"mimeType"`
		Size        int64             `json:"size"`
		CreatedTime time.Time         `json:"createdTime,omitempty"`
		Properties  map[string]string `json:"appProperties,omitempty"`
	}{
		ID:          f.ID,
		Name:        f.Name,
		MimeType:    f.MimeType,
		Size:        f.Size,
		CreatedTime: f.CreatedTime,
		Properties:  f.Properties,
	})
}
