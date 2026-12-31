!macro VINC_STOP_ENGINE
  nsExec::Exec 'taskkill /F /T /IM vinc.exe'
  Pop $0
  nsExec::Exec 'taskkill /F /T /IM vinc-sidecar.exe'
  Pop $0
  Sleep 300
!macroend

!macro NSIS_HOOK_PREINSTALL
  DetailPrint "Stopping the Vinc engine to release its file lock..."
  !insertmacro VINC_STOP_ENGINE
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  DetailPrint "Stopping the Vinc engine..."
  !insertmacro VINC_STOP_ENGINE
!macroend
