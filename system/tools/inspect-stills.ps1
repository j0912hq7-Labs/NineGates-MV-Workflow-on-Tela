param([Parameter(Mandatory)][string]$Manifest,[string]$Status)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName PresentationCore,PresentationFramework,WindowsBase
$items=Get-Content -LiteralPath $Manifest -Encoding utf8 -Raw | ConvertFrom-Json
$loaded=[Collections.Generic.List[object]]::new()
foreach($entry in $items){
 $resolved=(Get-Item -LiteralPath $entry.path -ErrorAction Stop).FullName
 if ([IO.Path]::GetExtension($resolved) -ne '.png' -or (Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash -ne $entry.sha256){throw 'Image changed'}
 $stream=[IO.MemoryStream]::new([IO.File]::ReadAllBytes($resolved),$false)
 try {
  $img=[Windows.Media.Imaging.BitmapImage]::new()
  $img.BeginInit()
  $img.CacheOption=[Windows.Media.Imaging.BitmapCacheOption]::OnLoad
  $img.StreamSource=$stream
  $img.EndInit()
  $img.Freeze()
  $loaded.Add([pscustomobject]@{source=$img;title=$entry.title;note=$entry.note})
 }finally{$stream.Dispose()}
}
$xml=@"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" Title="LMV   /   CHR-A01 看片室" Background="#101418" Foreground="#F8F4EB" Width="1220" Height="830" MinWidth="720" MinHeight="480" FontFamily="Microsoft YaHei UI" FontSize="15" WindowStartupLocation="CenterScreen">
<DockPanel Margin="20,15,20,15">
<StackPanel DockPanel.Dock="Top">
<TextBlock Text="L M V     /     CHR-A01     ·     本机核片" FontSize="14" Foreground="#D7BB88" Margin="0,0,0,10"/>
<DockPanel Margin="0,0,0,10">
<Button DockPanel.Dock="Right" Name="Next" Content="下一张  →" Padding="15,6" Margin="6,0,0,0"/>
<Button DockPanel.Dock="Right" Name="Prev" Content="←  上一张" Padding="15,6" Margin="6,0,0,0"/>
<Button DockPanel.Dock="Right" Name="Zoom" Content="原始像素" Padding="15,6" Margin="6,0,0,0"/>
<ComboBox Name="Choices" Padding="10,6" VerticalContentAlignment="Center"/>
</DockPanel>
</StackPanel>
<StackPanel DockPanel.Dock="Bottom" Margin="0,12,0,0">
<TextBlock Name="caption" FontSize="16" Foreground="#E7E3DA" TextWrapping="Wrap"/>
<TextBlock Name="sub" Foreground="#9EAEB8" FontSize="13" Margin="0,6,0,0" TextWrapping="Wrap"/>
</StackPanel>
<ScrollViewer Name="Scroll" HorizontalScrollBarVisibility="Disabled" VerticalScrollBarVisibility="Disabled" Background="#050709" Focusable="False">
<Image Name="View" Stretch="Uniform" RenderOptions.BitmapScalingMode="HighQuality" HorizontalAlignment="Center" VerticalAlignment="Center"/>
</ScrollViewer>
</DockPanel>
</Window>
"@
$window=[Windows.Markup.XamlReader]::Parse($xml)
$window.Height=[Math]::Min(830,[Windows.SystemParameters]::WorkArea.Height-48)
$window.Width=[Math]::Min(1220,[Windows.SystemParameters]::WorkArea.Width-60)
$choice=$window.FindName('Choices')
$photo=$window.FindName('View')
$view=$window.FindName('Scroll')
$zoom=$window.FindName('Zoom')
foreach($entry in $loaded){[void]$choice.Items.Add($entry.title)}
function Show-LMVSelectedPlate {
 if($choice.SelectedIndex -lt 0){return}
 $item=$loaded[$choice.SelectedIndex]
 $photo.Source=$item.source
 $view.HorizontalScrollBarVisibility='Disabled'
 $view.VerticalScrollBarVisibility='Disabled'
 $photo.Stretch='Uniform'
 $photo.Width=[double]::NaN
 $photo.Height=[double]::NaN
 $zoom.Content='原始像素'
 $window.FindName('caption').Text=$item.note
 $window.FindName('sub').Text="$($item.source.PixelWidth) × $($item.source.PixelHeight)     ·     $($choice.SelectedIndex+1) / $($loaded.Count)     ·     左右方向键切换，Esc 关闭。图片已读入内存，清理磁盘后仍可看，关闭后不另存。"
}
$choice.Add_SelectionChanged({Show-LMVSelectedPlate})
$window.FindName('Next').Add_Click({$choice.SelectedIndex=($choice.SelectedIndex+1)%$loaded.Count})
$window.FindName('Prev').Add_Click({$choice.SelectedIndex=($choice.SelectedIndex+$loaded.Count-1)%$loaded.Count})
$zoom.Add_Click({
 if($photo.Stretch -eq 'Uniform'){
  $view.HorizontalScrollBarVisibility='Auto';$view.VerticalScrollBarVisibility='Auto'
  $dpi=[Windows.Media.VisualTreeHelper]::GetDpi($window)
  $photo.Stretch='Fill'
  $photo.Width=$photo.Source.PixelWidth/$dpi.DpiScaleX
  $photo.Height=$photo.Source.PixelHeight/$dpi.DpiScaleY
  $zoom.Content='适合窗口'
 }else{Show-LMVSelectedPlate}
})
$window.Add_PreviewKeyDown({
 param($sender,$event)
 switch($event.Key.ToString()){
  'Left' {$choice.SelectedIndex=($choice.SelectedIndex+$loaded.Count-1)%$loaded.Count;$event.Handled=$true}
  'Right' {$choice.SelectedIndex=($choice.SelectedIndex+1)%$loaded.Count;$event.Handled=$true}
  'Escape' {$window.Close()}
 }
})
$choice.SelectedIndex=0
$window.Add_ContentRendered({
 if($Status -and !(Test-Path -LiteralPath $Status)){
  [IO.File]::WriteAllText($Status, "Rendered $($loaded.Count) exposures $($photo.ActualWidth) x $($photo.ActualHeight)")
 }
})
[void]$window.ShowDialog()
