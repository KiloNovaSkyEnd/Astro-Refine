#define NOMINMAX
#include <Windows.h>

#include <array>
#include <charconv>
#include <memory>
#include <span>
#include <vector>

#include <pcl/AutoViewLock.h>
#include <pcl/CheckBox.h>
#include <pcl/ComboBox.h>
#include <pcl/Console.h>
#include <pcl/Label.h>
#include <pcl/ExternalProcess.h>
#include <pcl/File.h>
#include <pcl/ImageWindow.h>
#include <pcl/MetaModule.h>
#include <pcl/MetaParameter.h>
#include <pcl/MetaProcess.h>
#include <pcl/NumericControl.h>
#include <pcl/ProcessImplementation.h>
#include <pcl/ProcessInterface.h>
#include <pcl/PushButton.h>
#include <pcl/Sizer.h>
#include <pcl/SectionBar.h>
#include <pcl/XISF.h>

extern "C" IMAGE_DOS_HEADER __ImageBase;

namespace pcl
{
namespace
{
class RestorationModule : public MetaModule
{
public:
   const char* Version() const override { return PCL_MODULE_VERSION_S( 00, 02, 00, 0001, eng, exp ); }
   IsoString Name() const override { return "AstroRestoreModels"; }
   String Description() const override { return "AstroRestore Models research processes"; }
   String OriginalFileName() const override { return "AstroRestoreModels-pxm.dll"; }
};

String EngineDirectory()
{
   wchar_t path[32768];
   DWORD length = ::GetModuleFileNameW( reinterpret_cast<HMODULE>( &__ImageBase ), path, 32768 );
   if ( length == 0 || length >= 32768 )
      throw Error( "Cannot determine the AstroRestore module path." );
   for ( DWORD i = 0; i < length; ++i )
      if ( path[i] == L'\\' )
         path[i] = L'/';
   return File::ExtractDirectory( String( path, 0, length ) );
}

String EngineExecutable()
{
   const String directory = EngineDirectory();
   const String configuration = directory + "/AstroRestoreModels-engine.txt";
   if ( File::Exists( configuration ) )
   {
      const IsoString text = File::ReadTextFile( configuration ).Trimmed();
      return String::UTF8ToUTF16( text.c_str() );
   }
   return directory + "/AstroRestoreModels/AstroRestoreModels.exe";
}

String ComputeDeviceId( int index )
{
   if ( index == 0 )
      return "auto";
   if ( index == 3 )
      return "cpu";
   return String().Format( "dml%d", index < 3 ? index - 1 : index - 2 );
}

int ComputeDeviceIndex( const String& id )
{
   if ( id == "cpu" )
      return 3;
   int adapter = 0;
   if ( id.StartsWith( "dml" ) && id.Substring( 3 ).TryToInt( adapter ) && adapter >= 0 && adapter <= 61 )
      return adapter < 2 ? adapter + 1 : adapter + 2;
   throw Error( "Unrecognized benchmark compute device." );
}

String ProcessText( const ByteArray& bytes )
{
   return bytes.IsEmpty() ? String()
      : String::UTF8ToUTF16( reinterpret_cast<const char*>( bytes.Begin() ), 0, bytes.Length() );
}

struct TileFiles
{
   String prefix = File::UniqueFileName( File::SystemTempDirectory(), 16, "astro-model-" );
   String input = prefix + "-input.xisf";
   String output = prefix + "-output.xisf";
   String stars = prefix + "-stars.xisf";

   ~TileFiles()
   {
      for ( const String& path : { input, output, stars } )
         try
         {
            if ( File::Exists( path ) )
               File::Remove( path );
         }
         catch ( ... )
         {
         }
   }
};

enum class Product { ML5, NOISE31, STARS11 };
enum class Kind { Real, Integer, Boolean };
enum class Key { Overlap, Device, StarSharpen, Halo, Nonstellar, PSF, AutoPSF, CorrectOnly, Lunar,
                 Strength, Iterations, Frequency, SplitBands, ColorSplit, FrequencySplit, Intensity, Color,
                 High, Low, HighI, LowI, HighC, LowC, Stars, Screen };

struct ParameterSpec
{
   Key key;
   const char* id;
   const char* label;
   Kind kind;
   double initial = 0;
   double minimum = 0;
   double maximum = 1;
};

constexpr ParameterSpec overlap{ Key::Overlap, "overlap", "Tile Overlap:", Kind::Real, .2, 0, .5 };
constexpr ParameterSpec device{ Key::Device, "computeDevice", "", Kind::Integer, 0, 0, 63 };
constexpr ParameterSpec detail[] = {
   overlap, device,
   { Key::StarSharpen, "sharpenStars", "Sharpen Stars:", Kind::Real, .5, 0, .7 },
   { Key::Halo, "adjustHalos", "Adjust Star Halos:", Kind::Real, .26, -.5, .5 },
   { Key::Nonstellar, "sharpenNonstellar", "Sharpen Nonstellar:", Kind::Real, .5 },
   { Key::AutoPSF, "automaticPSF", "Automatic PSF", Kind::Boolean, 1 },
   { Key::PSF, "psfDiameter", "PSF Diameter (pixels):", Kind::Real, 0, 0, 8 },
   { Key::CorrectOnly, "correctOnly", "Correct Only", Kind::Boolean },
   { Key::Lunar, "lunarPlanetary", "Lunar/Planetary Mode", Kind::Boolean }
};
constexpr ParameterSpec noise[] = {
   overlap, device,
   { Key::Strength, "strength", "Denoise:", Kind::Real, 1 },
   { Key::Iterations, "iterations", "Iterations:", Kind::Integer, 2, 1, 5 },
   { Key::Frequency, "frequencyScale", "HF/LF Scale (pixels):", Kind::Real, 5, 1, 100 },
   { Key::SplitBands, "splitBands", "", Kind::Boolean },
   { Key::ColorSplit, "colorSeparation", "Intensity/Color Separation", Kind::Boolean },
   { Key::FrequencySplit, "frequencySeparation", "Frequency Separation", Kind::Boolean },
   { Key::Intensity, "denoiseIntensity", "Denoise Intensity:", Kind::Real, .70 },
   { Key::Color, "denoiseColor", "Denoise Color:", Kind::Real, .80 },
   { Key::High, "denoiseHighFrequency", "Denoise HF:", Kind::Real, .90 },
   { Key::Low, "denoiseLowFrequency", "Denoise LF:", Kind::Real, .90 },
   { Key::HighI, "highFrequencyIntensity", "Denoise HF Intensity:", Kind::Real, .61 },
   { Key::LowI, "lowFrequencyIntensity", "Denoise LF Intensity:", Kind::Real, .26 },
   { Key::HighC, "highFrequencyColor", "Denoise HF Color:", Kind::Real, .81 },
   { Key::LowC, "lowFrequencyColor", "Denoise LF Color:", Kind::Real, .59 }
};
constexpr ParameterSpec stars[] = {
   overlap, device,
   { Key::Stars, "outputStars", "Generate Star Image", Kind::Boolean, 1 },
   { Key::Screen, "screenRecomposition", "Unscreen Stars", Kind::Boolean }
};

struct ProductSpec
{
   Product product;
   const char* id;
   const char* command;
   const char* title;
   std::span<const ParameterSpec> controls;
};

constexpr ProductSpec products[] = {
   { Product::ML5, "AstroRefineDetailRestoration", "detail", "Astro Refine Detail Restoration", detail },
   { Product::NOISE31, "AstroRefineNoiseReduction", "denoise", "Astro Refine Noise Reduction", noise },
   { Product::STARS11, "AstroRefineStarSeparation", "stars", "Astro Refine Star Separation", stars }
};

template <class Meta>
class NumberParameter : public Meta
{
public:
   NumberParameter( MetaProcess* process, const ParameterSpec& spec ) : Meta( process ), m_spec( spec ) {}
   IsoString Id() const override { return m_spec.id; }
   double DefaultValue() const override { return m_spec.initial; }
   double MinimumValue() const override { return m_spec.minimum; }
   double MaximumValue() const override { return m_spec.maximum; }

private:
   const ParameterSpec& m_spec;
};

class RealParameter : public NumberParameter<MetaDouble>
{
public:
   using NumberParameter<MetaDouble>::NumberParameter;
   // Preserve fractional values in generated process scripts and history.
   int Precision() const override { return 16; }
};

class BooleanParameter : public MetaBoolean
{
public:
   BooleanParameter( MetaProcess* process, const ParameterSpec& spec ) : MetaBoolean( process ), m_spec( spec ) {}
   IsoString Id() const override { return m_spec.id; }
   bool DefaultValue() const override { return m_spec.initial != 0; }

private:
   const ParameterSpec& m_spec;
};

constexpr size_t maxControls = std::size( noise );
using Parameters = std::array<const MetaParameter*, maxControls>;

String ArgumentNumber( double number )
{
   char buffer[64];
   const auto result = std::to_chars( buffer, buffer + sizeof buffer - 1, number );
   if ( result.ec != std::errc() )
      throw Error( "Unable to serialize an AstroRestore parameter." );
   *result.ptr = '\0';
   return String( buffer );
}

void WriteInput( const String& path, const ImageVariant& image )
{
   XISFWriter writer;
   XISFOptions format;
   format.compressionCodec = XISFCompression::None;
   writer.SetOptions( format );
   writer.SetCreatorApplication( "AstroRestore Models" );
   writer.Create( path, 1 );
   ImageOptions options;
   options.bitsPerSample = image.BitsPerSample();
   options.ieeefpSampleFormat = image.IsFloatSample();
   writer.SetImageOptions( options );
   image.PushSelections();
   try
   {
      image.ResetSelections();
      writer.WriteImage( image );
   }
   catch ( ... )
   {
      image.PopSelections();
      throw;
   }
   image.PopSelections();
   writer.Close();
}

void ReadOutput( Image& result, const String& path, const ImageVariant& source )
{
   XISFReader reader;
   reader.Open( path );
   if ( reader.NumberOfImages() != 1 )
      throw Error( "Expected one image from the AstroRestore engine." );
   reader.ReadImage( result );
   reader.Close();
   if ( result.Width() != source.Width() || result.Height() != source.Height()
        || result.NumberOfChannels() != source.NumberOfChannels() )
      throw Error( "AstroRestore returned an unexpected image size or channel count." );
}

class RestorationInstance : public ProcessImplementation
{
public:
   RestorationInstance( const MetaProcess* process, const ProductSpec& spec, const Parameters& parameters )
      : ProcessImplementation( process )
      , m_spec( spec )
      , m_parameters( parameters )
   {
      for ( size_t i = 0; i < spec.controls.size(); ++i )
         Set( i, spec.controls[i].initial );
   }

   void Assign( const ProcessImplementation& instance ) override
   {
      const auto* source = dynamic_cast<const RestorationInstance*>( &instance );
      if ( source && source->Meta() == Meta() )
         m_values = source->m_values;
   }

   void* LockParameter( const MetaParameter* parameter, size_type ) override
   {
      for ( size_t i = 0; i < m_spec.controls.size(); ++i )
         if ( parameter == m_parameters[i] )
         {
            switch ( m_spec.controls[i].kind )
            {
            case Kind::Boolean: return &m_values[i].boolean;
            case Kind::Integer: return &m_values[i].integer;
            case Kind::Real: return &m_values[i].real;
            }
         }
      return nullptr;
   }

   void Set( size_t index, double value )
   {
      switch ( m_spec.controls[index].kind )
      {
      case Kind::Boolean: m_values[index].boolean = value != 0; break;
      case Kind::Integer: m_values[index].integer = uint32( value ); break;
      case Kind::Real: m_values[index].real = value; break;
      }
   }

   double Value( size_t index ) const
   {
      switch ( m_spec.controls[index].kind )
      {
      case Kind::Boolean: return m_values[index].boolean ? 1 : 0;
      case Kind::Integer: return m_values[index].integer;
      case Kind::Real: return m_values[index].real;
      }
      return 0;
   }

   double Get( Key key ) const
   {
      for ( size_t i = 0; i < m_spec.controls.size(); ++i )
         if ( m_spec.controls[i].key == key )
            return Value( i );
      return 0;
   }

   void Set( Key key, double value )
   {
      for ( size_t i = 0; i < m_spec.controls.size(); ++i )
         if ( m_spec.controls[i].key == key )
         {
            Set( i, value );
            return;
         }
   }

   bool SeparatesColor() const { return Get( Key::ColorSplit ) || Get( Key::SplitBands ); }
   bool SeparatesFrequency() const { return Get( Key::FrequencySplit ) || Get( Key::SplitBands ); }

   bool CanExecuteOn( const View& view, String& reason ) const override
   {
      ImageVariant image = view.Image();
      if ( !view.IsMainView() || image.NumberOfChannels() != (image.IsColor() ? 3 : 1) )
      {
         reason = "AstroRestore Models expects a grayscale or RGB main view without alpha channels.";
         return false;
      }
      return true;
   }

   UndoFlags UndoMode( const View& ) const override { return UndoFlag::PixelData; }

   bool ExecuteOn( View& view ) override
   {
      String reason;
      if ( !CanExecuteOn( view, reason ) )
         throw Error( reason );
      const String exe = EngineExecutable();
      if ( !File::Exists( exe ) )
         throw Error( "AstroRestoreModels.exe was not found beside the module distribution." );

      AutoViewLock lock( view );
      ImageVariant image = view.Image();
      TileFiles files;
      WriteInput( files.input, image );

      ExternalProcess worker;
      StringList arguments = Arguments( files );
      if ( !image.IsFloatSample() && image.BitsPerSample() == 16 )
         arguments << "--depth" << "16U";
      worker.Start( exe, arguments );
      if ( !worker.WaitForStarted() || !worker.WaitForFinished( -1 ) || worker.ExitCode() != 0 )
      {
         ByteArray details = worker.StandardError();
         throw Error( String( "AstroRestore engine failed: " )
                      + String::UTF8ToUTF16( reinterpret_cast<const char*>( details.Begin() ), 0, details.Length() ) );
      }

      Image result, stars;
      ReadOutput( result, files.output, image );
      ImageWindow starsWindow;
      if ( Get( Key::Stars ) )
      {
         ReadOutput( stars, files.stars, image );
         starsWindow = ImageWindow( stars.Width(), stars.Height(), stars.NumberOfChannels(), 32,
                                    true, stars.IsColor(), false, view.Id() + "_Stars" );
      }
      try
      {
         if ( !starsWindow.IsNull() )
         {
            starsWindow.MainView().Image().CopyImage( stars );
            FITSKeywordArray keywords;
            if ( view.Window().GetKeywords( keywords ) )
               starsWindow.SetKeywords( keywords );
         }
         image.CopyImage( result );
      }
      catch ( ... )
      {
         if ( !starsWindow.IsNull() )
            starsWindow.ForceClose();
         throw;
      }
      if ( !starsWindow.IsNull() )
         starsWindow.Show();
      return true;
   }

private:
   struct ParameterValue { double real = 0; uint32 integer = 0; pcl_bool boolean; };
   const ProductSpec& m_spec;
   const Parameters& m_parameters;
   std::array<ParameterValue, maxControls> m_values;

   StringList Arguments( const TileFiles& files ) const
   {
      StringList args = StringList() << m_spec.command << files.input << files.output;
      auto number = [&]( const char* flag, Key key ) { args << flag << ArgumentNumber( Get( key ) ); };
      number( "--overlap", Key::Overlap );
      args << "--device" << ComputeDeviceId( int( Get( Key::Device ) ) );
      switch ( m_spec.product )
      {
      case Product::ML5:
         if ( Get( Key::CorrectOnly ) )
            args << "--correct-only";
         else
         {
            number( "--sharpen-stars", Key::StarSharpen );
            number( "--adjust-halos", Key::Halo );
            number( "--sharpen-nonstellar", Key::Nonstellar );
            if ( !Get( Key::AutoPSF ) || Get( Key::Lunar ) )
               number( "--psf-diameter", Key::PSF );
            if ( Get( Key::Lunar ) )
               args << "--lunar-planetary";
         }
         break;
      case Product::NOISE31:
         number( "--iterations", Key::Iterations );
         number( "--frequency-scale", Key::Frequency );
         if ( SeparatesColor() || SeparatesFrequency() )
         {
            const std::array<Key, 4> bands = SeparatesColor()
                ? (SeparatesFrequency() ? std::array{ Key::HighI, Key::LowI, Key::HighC, Key::LowC }
                                        : std::array{ Key::Intensity, Key::Intensity, Key::Color, Key::Color })
                : std::array{ Key::High, Key::Low, Key::High, Key::Low };
            args << "--band-strengths";
            for ( Key band : bands )
               args << ArgumentNumber( Get( band ) );
         }
         else
            number( "--strength", Key::Strength );
         break;
      case Product::STARS11:
         if ( Get( Key::Stars ) )
            args << "--stars-out" << files.stars << "--stars-mode" << (Get( Key::Screen ) ? "screen" : "add");
         break;
      }
      return args;
   }
};

class RestorationInterface : public ProcessInterface
{
public:
   RestorationInterface( MetaProcess* process, const ProductSpec& spec, const Parameters& parameters )
      : m_process( process )
      , m_spec( spec )
      , m_parameters( parameters )
      , m_instance( process, spec, parameters )
   {
   }

   IsoString Id() const override { return IsoString( m_spec.id ) + "Interface"; }
   MetaProcess* Process() const override { return m_process; }

   bool Launch( const MetaProcess& process, const ProcessImplementation*, bool& dynamic, unsigned& ) override
   {
      if ( &process != m_process )
         return false;
      dynamic = false;
      if ( !m_layout )
      {
         m_layout = std::make_unique<VerticalSizer>();
         m_engineOptions = std::make_unique<Control>( *this );
         m_layout->SetMargin( 8 );
         m_layout->SetSpacing( 5 );
         for ( size_t i = 0; i < m_spec.controls.size(); ++i )
         {
            const ParameterSpec& spec = m_spec.controls[i];
            if ( spec.key == Key::SplitBands || spec.key == Key::Device )
               continue;
            if ( spec.kind == Kind::Boolean )
            {
               auto& box = m_checkBoxes[i];
               box = std::make_unique<CheckBox>( spec.label, *this );
               box->OnClick( static_cast<Button::click_event_handler>( &RestorationInterface::OnCheck ), *this );
            }
            else
            {
               auto& edit = m_numericEdits[i];
               edit = std::make_unique<NumericControl>( spec.key == Key::Overlap ? *m_engineOptions : *this );
               edit->label.SetText( spec.label );
               edit->label.SetScaledFixedWidth( 132 );
               edit->DisableAutoAdjustEditWidth();
               edit->edit.SetScaledFixedWidth( 48 );
               edit->slider.SetScaledMinWidth( 185 );
               edit->slider.SetRange( 0, spec.key == Key::Iterations ? 4 : 200 );
               edit->SetReal( spec.kind == Kind::Real );
               edit->SetRange( spec.minimum, spec.maximum );
               edit->SetPrecision( spec.key == Key::Frequency || spec.key == Key::PSF ? 1 : 2 );
               if ( spec.key == Key::Frequency )
                  edit->EnableExponentialResponse();
               edit->OnValueUpdated( static_cast<NumericEdit::value_event_handler>( &RestorationInterface::OnNumber ), *this );
            }
         }

         m_layout->AddSpacing( 29 );
         m_modelLabel = std::make_unique<Label>( "ML Version:", *this );
         m_modelLabel->SetTextAlignment( TextAlign::Right | TextAlign::VertCenter );
         m_modelLabel->SetScaledFixedWidth( 132 );
         m_model = std::make_unique<ComboBox>( *this );
         m_model->AddItem( m_spec.product == Product::ML5 ? "Latest (ML 5)"
                           : m_spec.product == Product::NOISE31 ? "Latest (ML 3.1)" : "ML 11" );
         m_model->SetCurrentItem( 0 );
         m_rows.emplace_back( std::make_unique<HorizontalSizer>() );
         auto& modelRow = *m_rows.back();
         modelRow.SetSpacing( 5 );
         modelRow.Add( *m_modelLabel );
         modelRow.Add( *m_model );
         modelRow.AddStretch();
         m_layout->Add( modelRow );

         switch ( m_spec.product )
         {
         case Product::ML5:
            Heading( "Stellar Adjustments" );
            Add( *m_layout, Key::StarSharpen );
            Add( *m_layout, Key::Halo );
            Heading( "Nonstellar Adjustments" );
            Add( *m_layout, Key::AutoPSF );
            Add( *m_layout, Key::PSF );
            Add( *m_layout, Key::Nonstellar );
            Heading( "Options" );
            AddPair( Key::CorrectOnly, Key::Lunar );
            break;
         case Product::NOISE31:
            Heading( "Options" );
            AddPair( Key::ColorSplit, Key::FrequencySplit );
            Heading( "Denoise" );
            for ( Key key : { Key::Strength, Key::Intensity, Key::Color, Key::High, Key::Low, Key::HighI,
                              Key::HighC, Key::LowI, Key::LowC, Key::Frequency, Key::Iterations } )
               Add( *m_layout, key );
            break;
         case Product::STARS11:
            Heading( "Options" );
            AddPair( Key::Stars, Key::Screen );
            break;
         }
         m_additional = std::make_unique<SectionBar>( *this );
         m_additional->SetTitle( "Additional Options" );
         m_engineLayout = std::make_unique<VerticalSizer>();
         Add( *m_engineLayout, Key::Overlap );
         m_engineLayout->SetSpacing( 5 );
         m_deviceLabel = std::make_unique<Label>( "Compute Device:", *m_engineOptions );
         m_deviceLabel->SetTextAlignment( TextAlign::Right | TextAlign::VertCenter );
         m_deviceLabel->SetScaledFixedWidth( 132 );
         m_device = std::make_unique<ComboBox>( *m_engineOptions );
         for ( const char* name : { "Automatic", "DirectML 0", "DirectML 1", "CPU" } )
            m_device->AddItem( name );
         m_device->OnItemSelected( static_cast<ComboBox::item_event_handler>( &RestorationInterface::OnDevice ), *this );
         m_rows.emplace_back( std::make_unique<HorizontalSizer>() );
         auto& deviceRow = *m_rows.back();
         deviceRow.SetSpacing( 5 );
         deviceRow.Add( *m_deviceLabel );
         deviceRow.Add( *m_device );
         m_fastest = std::make_unique<PushButton>( "Find Fastest", Bitmap::Null(), *m_engineOptions );
         m_fastest->OnClick( static_cast<Button::click_event_handler>( &RestorationInterface::OnFastest ), *this );
         deviceRow.Add( *m_fastest );
         deviceRow.AddStretch();
         m_engineLayout->Add( deviceRow );
         m_engineOptions->SetSizer( *m_engineLayout );
         m_additional->SetSection( *m_engineOptions );
         m_additional->OnToggleSection(
            static_cast<SectionBar::section_event_handler>( &RestorationInterface::OnToggle ), *this );
         m_layout->Add( *m_additional );
         m_layout->Add( *m_engineOptions );
         m_engineOptions->Hide();
         SetSizer( *m_layout );
         SetScaledMinWidth( 404 );
         SetWindowTitle( m_spec.title );
      }
      Refresh();
      return true;
   }

   ProcessImplementation* NewProcess() const override { return m_process->Clone( m_instance ); }
   bool RequiresInstanceValidation() const override { return true; }

   bool ValidateProcess( const ProcessImplementation& instance, String& reason ) const override
   {
      if ( instance.Meta() == m_process && dynamic_cast<const RestorationInstance*>( &instance ) )
         return true;
      reason = "The process instance belongs to another AstroRestore model.";
      return false;
   }

   bool ImportProcess( const ProcessImplementation& instance ) override
   {
      String reason;
      if ( !ValidateProcess( instance, reason ) )
         return false;
      m_instance.Assign( instance );
      Refresh();
      return true;
   }

   void ResetInstance() override
   {
      m_instance.Assign( RestorationInstance( m_process, m_spec, m_parameters ) );
      Refresh();
   }

private:
   MetaProcess* m_process;
   const ProductSpec& m_spec;
   const Parameters& m_parameters;
   RestorationInstance m_instance;
   std::unique_ptr<VerticalSizer> m_layout;
   std::array<std::unique_ptr<CheckBox>, maxControls> m_checkBoxes;
   std::array<std::unique_ptr<NumericControl>, maxControls> m_numericEdits;
   std::vector<std::unique_ptr<Label>> m_headings;
   std::vector<std::unique_ptr<HorizontalSizer>> m_rows;
   std::unique_ptr<Label> m_modelLabel;
   std::unique_ptr<ComboBox> m_model;
   std::unique_ptr<Label> m_deviceLabel;
   std::unique_ptr<ComboBox> m_device;
   std::unique_ptr<PushButton> m_fastest;
   std::unique_ptr<SectionBar> m_additional;
   std::unique_ptr<Control> m_engineOptions;
   std::unique_ptr<VerticalSizer> m_engineLayout;

   void Heading( const char* text )
   {
      m_headings.emplace_back( std::make_unique<Label>( text, *this ) );
      pcl::Font font = m_headings.back()->Font();
      font.SetBold();
      m_headings.back()->SetFont( font );
      m_layout->AddSpacing( 9 );
      m_layout->Add( *m_headings.back() );
   }

   void Add( pcl::Sizer& sizer, Key key )
   {
      for ( size_t i = 0; i < m_spec.controls.size(); ++i )
         if ( m_spec.controls[i].key == key )
         {
            if ( m_checkBoxes[i] )
               sizer.Add( *m_checkBoxes[i] );
            else
               sizer.Add( *m_numericEdits[i] );
            return;
         }
   }

   void AddPair( Key left, Key right )
   {
      m_rows.emplace_back( std::make_unique<HorizontalSizer>() );
      auto& row = *m_rows.back();
      row.SetSpacing( 10 );
      Add( row, left );
      Add( row, right );
      row.AddStretch();
      m_layout->Add( row );
   }

   void OnToggle( SectionBar&, Control&, bool start )
   {
      if ( !start )
         AdjustToContents();
   }

   void OnDevice( ComboBox&, int index )
   {
      if ( index >= 0 )
         m_instance.Set( Key::Device, index );
   }

   void OnFastest( Button&, bool )
   {
      Console console;
      try
      {
         const String exe = EngineExecutable();
         if ( !File::Exists( exe ) )
            throw Error( "AstroRestoreModels.exe was not found beside the module distribution." );
         console.Show();
         console.WriteLn( "<end><cbr>Finding the fastest compute device..." );
         ExternalProcess worker;
         const StringList args = StringList() << "benchmark" << m_spec.command << "--device-id-only";
         worker.Start( exe, args );
         if ( !worker.WaitForStarted() || !worker.WaitForFinished( -1 ) || worker.ExitCode() != 0 )
            throw Error( "AstroRestore benchmark failed: " + ProcessText( worker.StandardError() ) );
         console.WriteLn( ProcessText( worker.StandardError() ).Trimmed() );
         const String id = ProcessText( worker.StandardOutput() ).Trimmed();
         m_instance.Set( Key::Device, ComputeDeviceIndex( id ) );
         Refresh();
         console.WriteLn( "Fastest: " + id );
      }
      catch ( const Error& error )
      {
         console.CriticalLn( "<end><cbr>*** " + error.Message() );
      }
   }

   bool Visible( Key key ) const
   {
      bool color = m_instance.SeparatesColor(), frequency = m_instance.SeparatesFrequency();
      switch ( key )
      {
      case Key::Strength: return !color && !frequency;
      case Key::Intensity:
      case Key::Color: return color && !frequency;
      case Key::High:
      case Key::Low: return !color && frequency;
      case Key::HighI:
      case Key::LowI:
      case Key::HighC:
      case Key::LowC: return color && frequency;
      case Key::Frequency: return frequency;
      default: return true;
      }
   }

   void Refresh()
   {
      if ( !m_layout )
         return;
      const int device = int( m_instance.Get( Key::Device ) );
      while ( m_device->NumberOfItems() <= device )
         m_device->AddItem( String().Format( "DirectML %d", m_device->NumberOfItems() - 2 ) );
      m_device->SetCurrentItem( device );
      bool correct = m_instance.Get( Key::CorrectOnly ), lunar = m_instance.Get( Key::Lunar ) && !correct;
      bool automatic = correct || (m_instance.Get( Key::AutoPSF ) && !lunar);
      for ( size_t i = 0; i < m_spec.controls.size(); ++i )
      {
         Key key = m_spec.controls[i].key;
         double value = m_instance.Value( i );
         if ( auto& box = m_checkBoxes[i] )
         {
            if ( key == Key::AutoPSF )
               value = automatic;
            else if ( key == Key::Lunar )
               value = lunar;
            else if ( key == Key::ColorSplit )
               value = m_instance.SeparatesColor();
            else if ( key == Key::FrequencySplit )
               value = m_instance.SeparatesFrequency();
            bool enabled = key == Key::AutoPSF ? !(correct || lunar)
                         : key == Key::Lunar ? !correct
                         : key == Key::CorrectOnly ? !lunar
                         : key == Key::Screen ? m_instance.Get( Key::Stars ) != 0 : true;
            box->SetChecked( value != 0 && (key != Key::Screen || enabled) );
            box->Enable( enabled );
         }
         else if ( auto& edit = m_numericEdits[i] )
         {
            bool pinned = ((key == Key::StarSharpen || key == Key::Halo) && (correct || lunar))
                          || (key == Key::Nonstellar && correct) || (key == Key::PSF && automatic);
            edit->SetValue( pinned ? 0 : value );
            edit->Enable( !pinned );
            edit->SetVisible( Visible( key ) );
         }
      }
      AdjustToContents();
   }

   void OnCheck( Button& sender, bool checked )
   {
      for ( size_t i = 0; i < m_spec.controls.size(); ++i )
         if ( m_checkBoxes[i].get() == &sender )
         {
            Key key = m_spec.controls[i].key;
            if ( (key == Key::ColorSplit || key == Key::FrequencySplit) && m_instance.Get( Key::SplitBands ) )
               for ( size_t j = 0; j < m_spec.controls.size(); ++j )
               {
                  Key oldKey = m_spec.controls[j].key;
                  if ( oldKey == Key::SplitBands || oldKey == Key::ColorSplit || oldKey == Key::FrequencySplit )
                     m_instance.Set( j, oldKey != Key::SplitBands );
               }
            if ( key == Key::Stars && !checked )
               for ( size_t j = 0; j < m_spec.controls.size(); ++j )
                  if ( m_spec.controls[j].key == Key::Screen )
                     m_instance.Set( j, false );
            m_instance.Set( i, checked );
            Refresh();
            break;
         }
   }

   void OnNumber( NumericEdit& sender, double value )
   {
      for ( size_t i = 0; i < m_spec.controls.size(); ++i )
         if ( m_numericEdits[i].get() == &sender )
         {
            m_instance.Set( i, value );
            break;
         }
   }
};

class RestorationProcess : public MetaProcess
{
public:
   explicit RestorationProcess( const ProductSpec& spec ) : m_spec( spec )
   {
      for ( size_t i = 0; i < spec.controls.size(); ++i )
      {
         const ParameterSpec& parameter = spec.controls[i];
         switch ( parameter.kind )
         {
         case Kind::Boolean: m_parameters[i] = new BooleanParameter( this, parameter ); break;
         case Kind::Integer: m_parameters[i] = new NumberParameter<MetaUInt32>( this, parameter ); break;
         case Kind::Real: m_parameters[i] = new RealParameter( this, parameter ); break;
         }
      }
      m_interface = new RestorationInterface( this, m_spec, m_parameters );
   }

   IsoString Id() const override { return m_spec.id; }
   IsoString Category() const override { return "AstroRefine"; }
   String Description() const override { return m_spec.title; }
   ProcessInterface* DefaultInterface() const override { return m_interface; }
   ProcessImplementation* Create() const override { return new RestorationInstance( this, m_spec, m_parameters ); }

   ProcessImplementation* Clone( const ProcessImplementation& instance ) const override
   {
      const auto* source = dynamic_cast<const RestorationInstance*>( &instance );
      if ( !source || source->Meta() != this )
         return nullptr;
      auto* copy = new RestorationInstance( this, m_spec, m_parameters );
      copy->Assign( *source );
      return copy;
   }

private:
   const ProductSpec& m_spec;
   Parameters m_parameters{};
   RestorationInterface* m_interface;
};
} // namespace
} // namespace pcl

PCL_MODULE_EXPORT pcl::int32 InstallPixInsightModule( pcl::int32 mode )
{
   new pcl::RestorationModule;
   if ( mode == pcl::InstallMode::FullInstall )
      for ( const auto& product : pcl::products )
         new pcl::RestorationProcess( product );
   return 0;
}
