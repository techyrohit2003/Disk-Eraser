-- Disk Eraser: starts the tool, opens its page, and stays in the Dock while the tool runs.
-- It stays open so that the Mac's permission boxes name "Disk Eraser".
-- The work is in start.sh.
global misses

on startTool()
	try
		do shell script quoted form of (POSIX path of (path to resource "start.sh"))
	on error problem
		display dialog "Disk Eraser could not start." & return & return & problem buttons {"OK"} default button 1 with icon stop
	end try
end startTool

on run
	set misses to 0
	startTool()
end run

on reopen
	startTool()
end reopen

on idle
	-- Quit by itself once the tool has stopped (it stops 10 minutes after its page was last open).
	try
		do shell script "/usr/bin/curl -s --max-time 3 http://127.0.0.1:8642/ | /usr/bin/grep -q '<title>Disk Eraser</title>'"
		set misses to 0
	on error
		set misses to misses + 1
		if misses >= 3 then quit
	end try
	return 5
end idle
