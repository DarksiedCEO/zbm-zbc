package main

import (
	"crypto/rand"
	"encoding/hex"
	"strings"
	"testing"
)

func svcidTestKey(t *testing.T) string {
	t.Helper()
	var b [32]byte
	if _, err := rand.Read(b[:]); err != nil {
		t.Fatal(err)
	}
	return hex.EncodeToString(b[:])
}

func svcidEnv(m map[string]string) func(string) string { return func(k string) string { return m[k] } }

func TestDetectionSignerOffReadsNothing(t *testing.T) {
	for _, mode := range []string{"", "off", "OFF"} {
		read := map[string]bool{}
		s, err := detectionSignerFromEnv(func(k string) string {
			read[k] = true
			if k == svcidModeEnv {
				return mode
			}
			return "garbage"
		})
		if s != nil || err != nil {
			t.Fatalf("mode %q: signer=%v err=%v", mode, s, err)
		}
		if len(read) != 1 || !read[svcidModeEnv] {
			t.Fatalf("mode %q read %v; off must read only %s", mode, read, svcidModeEnv)
		}
	}
}

func TestDetectionSignerOn(t *testing.T) {
	key := svcidTestKey(t)
	s, err := detectionSignerFromEnv(svcidEnv(map[string]string{svcidModeEnv: "on", svcidKidEnv: "orch-a", svcidKeyEnv: key}))
	if err != nil || s == nil {
		t.Fatalf("signer=%v err=%v", s, err)
	}
}

func TestDetectionSignerRefusals(t *testing.T) {
	key := svcidTestKey(t)
	cases := []struct {
		env  map[string]string
		want string
	}{
		{map[string]string{svcidModeEnv: "yes"}, "must be off or on"},
		{map[string]string{svcidModeEnv: "dual"}, "must be off or on"},
		{map[string]string{svcidModeEnv: "on"}, "needs"},
		{map[string]string{svcidModeEnv: "on", svcidKidEnv: "orch-a"}, "needs"},
		{map[string]string{svcidModeEnv: "on", svcidKeyEnv: key}, "needs"},
		{map[string]string{svcidModeEnv: "on", svcidKidEnv: "orch-a", svcidKeyEnv: "${{detection.KEY}}"}, "unresolved"},
		{map[string]string{svcidModeEnv: "on", svcidKidEnv: "orch-a", svcidKeyEnv: strings.ToUpper(key)}, "64 lowercase hex"},
		{map[string]string{svcidModeEnv: "on", svcidKidEnv: "Orch A", svcidKeyEnv: key}, "key id"},
		{map[string]string{svcidModeEnv: "on", svcidKidEnv: "orch-a", svcidKeyEnv: key, inboundTokenName: key}, "must differ"},
		{map[string]string{svcidModeEnv: "on", svcidKidEnv: "orch-a", svcidKeyEnv: key, "LEDGER_SERVICE_TOKEN": key}, "must differ"},
		{map[string]string{svcidModeEnv: "on", svcidKidEnv: "orch-a", svcidKeyEnv: key, "DETECTION_SERVICE_TOKEN": key}, "must differ"},
	}
	for i, c := range cases {
		s, err := detectionSignerFromEnv(svcidEnv(c.env))
		if err == nil || s != nil {
			t.Errorf("case %d: accepted", i)
			continue
		}
		if !strings.Contains(err.Error(), c.want) {
			t.Errorf("case %d: err %q, want it to mention %q", i, err, c.want)
		}
		if strings.Contains(strings.ToLower(err.Error()), key[:16]) {
			t.Errorf("case %d: error echoes key material", i)
		}
	}
}
